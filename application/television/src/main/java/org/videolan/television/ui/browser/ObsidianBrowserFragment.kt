package org.videolan.television.ui.browser

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.ProgressBar
import android.widget.TextView
import androidx.core.os.bundleOf
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.RecyclerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.videolan.libvlc.Dialog
import org.videolan.medialibrary.MLServiceLocator
import org.videolan.medialibrary.Tools
import org.videolan.medialibrary.interfaces.Medialibrary
import org.videolan.medialibrary.interfaces.media.MediaWrapper
import org.videolan.medialibrary.media.MediaLibraryItem
import org.videolan.resources.CATEGORY
import org.videolan.resources.ITEM
import org.videolan.resources.VLCOptions
import org.videolan.resources.util.parcelable
import org.videolan.television.R
import org.videolan.television.ui.audioplayer.AudioPlayerActivity
import org.videolan.vlc.gui.DialogActivity
import org.videolan.vlc.gui.helpers.AudioUtil
import org.videolan.vlc.gui.view.StereoUiController
import org.videolan.vlc.interfaces.BrowserFragmentInterface
import org.videolan.vlc.media.MediaUtils
import org.videolan.vlc.repository.BrowserFavRepository
import org.videolan.vlc.util.DialogDelegate
import org.videolan.vlc.util.IDialogManager
import org.videolan.vlc.viewmodels.browser.BrowserModel
import org.videolan.vlc.viewmodels.browser.TYPE_FILE
import org.videolan.vlc.viewmodels.browser.TYPE_NETWORK
import org.videolan.vlc.viewmodels.browser.getBrowserModel

class ObsidianBrowserFragment : Fragment(), BrowserFragmentInterface, IDialogManager {

    private var category: Long = TYPE_NETWORK
    private var currentDir: MediaWrapper? = null
    private var isRootLevel: Boolean = true
    private var mediaLibraryMode: Boolean = false

    private var browserModel: BrowserModel? = null
    private lateinit var favRepo: BrowserFavRepository
    private val dialogsDelegate by lazy(LazyThreadSafetyMode.NONE) { DialogDelegate() }

    private lateinit var backdrop: ImageView
    private lateinit var btnBack: TextView
    private lateinit var titleView: TextView
    private lateinit var breadcrumbView: TextView
    private lateinit var btnFav: TextView
    private lateinit var btnAddServer: TextView
    private lateinit var btnToggle3d: TextView
    private lateinit var heroTitle: TextView
    private lateinit var heroBadge: TextView
    private lateinit var heroSub: TextView
    private lateinit var heroPlay3d: TextView
    private lateinit var heroPlay2d: TextView
    private lateinit var countView: TextView
    private lateinit var recycler: RecyclerView
    private lateinit var loadingView: View
    private lateinit var emptyView: TextView

    private val adapter = GridAdapter()
    private var focusedItem: MediaLibraryItem? = null
    private var heroArtJob: Job? = null
    private var isFavorite = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val args = arguments ?: Bundle()
        category = args.getLong(CATEGORY, TYPE_NETWORK)
        currentDir = args.parcelable(ITEM)
        isRootLevel = args.getBoolean(ARG_IS_ROOT, currentDir == null)
        mediaLibraryMode = args.getBoolean(ARG_MEDIALIB, false)
        favRepo = BrowserFavRepository.getInstance(requireContext())
        dialogsDelegate.observeDialogs(this, this)
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        return inflater.inflate(R.layout.tv_obsidian_browser, container, false)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)

        backdrop = view.findViewById(R.id.browser_backdrop)
        btnBack = view.findViewById(R.id.browser_btn_back)
        titleView = view.findViewById(R.id.browser_title)
        breadcrumbView = view.findViewById(R.id.browser_breadcrumb)
        btnFav = view.findViewById(R.id.browser_btn_fav)
        btnAddServer = view.findViewById(R.id.browser_btn_add_server)
        btnToggle3d = view.findViewById(R.id.browser_btn_3d_toggle)
        heroTitle = view.findViewById(R.id.browser_hero_title)
        heroBadge = view.findViewById(R.id.browser_hero_badge)
        heroSub = view.findViewById(R.id.browser_hero_sub)
        heroPlay3d = view.findViewById(R.id.browser_hero_play3d)
        heroPlay2d = view.findViewById(R.id.browser_hero_play2d)
        countView = view.findViewById(R.id.browser_count)
        recycler = view.findViewById(R.id.browser_recycler)
        loadingView = view.findViewById(R.id.browser_loading)
        emptyView = view.findViewById(R.id.browser_empty)

        recycler.layoutManager = GridLayoutManager(requireContext(), 6)
        recycler.adapter = adapter

        setupHeader()
        setupHeroButtons()
        setup3DToggle()
        loadContent()
    }

    private fun setupHeader() {
        val dir = currentDir
        titleView.text = when {
            dir != null && !dir.title.isNullOrBlank() -> dir.title
            mediaLibraryMode -> "Video Library"
            category == TYPE_FILE -> "Local Storage & Folders"
            else -> "Network SMB & Shares"
        }
        breadcrumbView.text = when {
            dir != null -> formatBreadcrumb(dir.uri)
            mediaLibraryMode -> "ALL INDEXED VIDEOS"
            category == TYPE_FILE -> "LOCAL STORAGE · USB · INTERNAL"
            else -> "NETWORK · SMB / UPnP / FTP"
        }

        btnBack.setOnClickListener {
            val fm = parentFragmentManager
            if (fm.backStackEntryCount > 0) fm.popBackStack()
            else activity?.finish()
        }

        if (!mediaLibraryMode && category == TYPE_NETWORK && isRootLevel) {
            btnAddServer.visibility = View.VISIBLE
            btnAddServer.setOnClickListener {
                val intent = Intent(requireContext(), DialogActivity::class.java)
                    .setAction(DialogActivity.KEY_SERVER)
                startActivity(intent)
            }
        } else {
            btnAddServer.visibility = View.GONE
        }

        if (!mediaLibraryMode && dir != null) {
            btnFav.visibility = View.VISIBLE
            refreshFavoriteState(dir.uri)
            btnFav.setOnClickListener { toggleFavorite(dir) }
        } else {
            btnFav.visibility = View.GONE
        }
    }

    private fun formatBreadcrumb(uri: Uri): String {
        val raw = Uri.decode(uri.toString())
        return raw.replace("smb://", "SMB › ").replace("file://", "").replace("/", " › ")
            .trimEnd(' ', '›')
    }

    private fun refreshFavoriteState(uri: Uri) {
        viewLifecycleOwner.lifecycleScope.launch {
            isFavorite = favRepo.browserFavExists(uri)
            updateFavButtonUi()
        }
    }

    private fun toggleFavorite(dir: MediaWrapper) {
        viewLifecycleOwner.lifecycleScope.launch {
            if (isFavorite) {
                favRepo.deleteBrowserFav(dir.uri)
                isFavorite = false
            } else {
                val title = dir.title.takeIf { !it.isNullOrBlank() } ?: dir.uri.lastPathSegment ?: "Share"
                if (dir.uri.scheme == "file") favRepo.addLocalFavItem(dir.uri, title, dir.artworkURL)
                else favRepo.addNetworkFavItem(dir.uri, title, dir.artworkURL)
                isFavorite = true
            }
            updateFavButtonUi()
        }
    }

    private fun updateFavButtonUi() {
        if (isFavorite) {
            btnFav.text = "★  Favorited"
            btnFav.setTextColor(Color.parseColor("#FCD34D"))
        } else {
            btnFav.text = "☆  Add Favorite"
            btnFav.setTextColor(Color.parseColor("#CBD5E1"))
        }
    }

    private fun setup3DToggle() {
        btnToggle3d.setOnClickListener {
            val mode = StereoUiController.toggleManual(requireContext())
            update3DToggleUi(mode)
        }
        StereoUiController.activeMode.observe(viewLifecycleOwner) { mode ->
            update3DToggleUi(mode)
        }
        update3DToggleUi(StereoUiController.currentMode)
    }

    private fun update3DToggleUi(mode: StereoUiController.StereoMode) {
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

    private fun setupHeroButtons() {
        heroPlay3d.setOnClickListener {
            val item = focusedItem ?: return@setOnClickListener
            openItem(item, force2D = false)
        }
        heroPlay2d.setOnClickListener {
            val item = focusedItem ?: return@setOnClickListener
            openItem(item, force2D = true)
        }
    }

    private fun loadContent() {
        loadingView.visibility = View.VISIBLE
        emptyView.visibility = View.GONE

        if (mediaLibraryMode) {
            viewLifecycleOwner.lifecycleScope.launch {
                val list = withContext(Dispatchers.IO) {
                    Medialibrary.getInstance().videos?.toList() ?: emptyList()
                }
                loadingView.visibility = View.GONE
                submitItems(list)
            }
            return
        }

        val url = currentDir?.uri?.toString()
        val bm = getBrowserModel(category = category, url = url)
        browserModel = bm

        bm.loading.observe(viewLifecycleOwner) { loading ->
            loadingView.visibility = if (loading && adapter.itemCount == 0) View.VISIBLE else View.GONE
            if (!loading && adapter.itemCount == 0) {
                emptyView.visibility = View.VISIBLE
            }
        }

        bm.dataset.observe(viewLifecycleOwner) { list ->
            val items = list?.toList() ?: emptyList()
            submitItems(items)
        }
    }

    private fun submitItems(items: List<MediaLibraryItem>) {
        val hadItems = adapter.itemCount > 0
        adapter.submit(items)
        countView.text = "${items.size} ${if (items.size == 1) "item" else "items"}"
        if (items.isNotEmpty()) {
            loadingView.visibility = View.GONE
            emptyView.visibility = View.GONE
            if (!hadItems) {
                bindHero(items[0])
                recycler.post {
                    recycler.findViewHolderForAdapterPosition(0)?.itemView?.requestFocus()
                }
            }
        } else if (loadingView.visibility != View.VISIBLE) {
            emptyView.visibility = View.VISIBLE
        }
    }

    private fun bindHero(item: MediaLibraryItem) {
        focusedItem = item
        heroTitle.text = item.title
        val mw = item as? MediaWrapper
        val isDir = mw?.type == MediaWrapper.TYPE_DIR
        val isAudio = !isDir && isAudioMedia(mw)
        val uriStr = mw?.uri?.toString() ?: ""
        val is3D = !isDir && !isAudio && StereoUiController.isLikely3DTitle("${item.title} $uriStr")

        if (isDir) {
            heroBadge.text = if (uriStr.startsWith("smb://")) "SMB FOLDER" else "FOLDER"
            heroBadge.visibility = View.VISIBLE
            heroSub.text = Uri.decode(uriStr.ifBlank { item.description ?: "Folder" })
            heroPlay3d.text = "Open Folder"
            heroPlay3d.visibility = View.VISIBLE
            heroPlay2d.visibility = View.GONE
        } else if (isAudio) {
            heroBadge.text = "AUDIO"
            heroBadge.visibility = View.VISIBLE
            heroPlay3d.text = "▶  Play Audio"
            heroPlay3d.visibility = View.VISIBLE
            heroPlay2d.visibility = View.GONE
            val dur = if (mw != null && mw.length > 0) Tools.millisToString(mw.length) + "  ·  " else ""
            heroSub.text = dur + Uri.decode(uriStr.ifBlank { item.description ?: "" })
        } else {
            if (is3D) {
                heroBadge.text = "H.264 MVC 3D"
                heroBadge.visibility = View.VISIBLE
                heroPlay3d.text = "▶  Play in 3D"
                heroPlay3d.visibility = View.VISIBLE
                heroPlay2d.visibility = View.VISIBLE
            } else {
                heroBadge.text = "2D VIDEO"
                heroBadge.visibility = View.VISIBLE
                heroPlay3d.text = "▶  Play"
                heroPlay3d.visibility = View.VISIBLE
                heroPlay2d.visibility = View.GONE
            }
            val dur = if (mw != null && mw.length > 0) Tools.millisToString(mw.length) + "  ·  " else ""
            heroSub.text = dur + Uri.decode(uriStr.ifBlank { item.description ?: "" })
        }

        heroArtJob?.cancel()
        val artMrl = item.artworkMrl
        if (!artMrl.isNullOrBlank()) {
            heroArtJob = viewLifecycleOwner.lifecycleScope.launch {
                val bmp = withContext(Dispatchers.IO) {
                    try { AudioUtil.readCoverBitmap(artMrl, 720) } catch (_: Throwable) { null }
                }
                if (bmp != null) backdrop.setImageBitmap(bmp) else backdrop.setImageDrawable(null)
            }
        } else {
            backdrop.setImageDrawable(null)
        }
    }

    private fun openItem(item: MediaLibraryItem, force2D: Boolean) {
        val act = activity ?: return
        val mw = item as? MediaWrapper ?: return
        if (mw.type == MediaWrapper.TYPE_DIR) {
            val next = newInstance(
                category = if (mw.uri.scheme == "file") TYPE_FILE.toLong() else TYPE_NETWORK.toLong(),
                item = mw,
                isRoot = false
            )
            parentFragmentManager.beginTransaction()
                .replace(R.id.tv_fragment_placeholder, next)
                .addToBackStack(mw.uri.toString())
                .commit()
        } else if (isAudioMedia(mw)) {
            val audioList = ArrayList<MediaWrapper>()
            for (it in adapter.getItems()) {
                if (it is MediaWrapper && it.type != MediaWrapper.TYPE_DIR && isAudioMedia(it)) {
                    audioList.add(it)
                }
            }
            if (audioList.isEmpty()) audioList.add(mw)
            val idx = audioList.indexOfFirst { it.uri == mw.uri }.coerceAtLeast(0)
            val intent = Intent(act, AudioPlayerActivity::class.java).apply {
                putExtra(AudioPlayerActivity.MEDIA_LIST, audioList)
                putExtra(AudioPlayerActivity.MEDIA_POSITION, idx)
            }
            startActivity(intent)
        } else {
            StereoUiController.force2DForNextPlayback = force2D
            VLCOptions.force2DNextMedia = force2D
            MediaUtils.openMedia(act, mw)
        }
    }

    private fun isAudioMedia(mw: MediaWrapper?): Boolean {
        if (mw == null || mw.type == MediaWrapper.TYPE_DIR) return false
        if (mw.type == MediaWrapper.TYPE_AUDIO) return true
        val path = (mw.uri?.path ?: mw.uri?.toString() ?: mw.title ?: "").lowercase()
        val ext = path.substringAfterLast('.', "")
        return ext in setOf("mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "alac", "aiff", "aif", "ape", "dsf", "dff", "wv", "mka", "ac3", "dts", "eac3", "thd", "pcm")
    }

    override fun refresh() {
        browserModel?.refresh()
    }

    override fun fireDialog(dialog: Dialog) {
        DialogActivity.dialog = dialog
        startActivity(Intent(DialogActivity.KEY_DIALOG, null, requireContext(), DialogActivity::class.java))
    }

    override fun dialogCanceled(dialog: Dialog?) {}

    private inner class GridAdapter : RecyclerView.Adapter<GridAdapter.VH>() {
        private val items = ArrayList<MediaLibraryItem>()

        fun getItems(): List<MediaLibraryItem> = items

        fun submit(list: List<MediaLibraryItem>) {
            items.clear()
            items.addAll(list)
            notifyDataSetChanged()
        }

        override fun getItemCount() = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.tv_obsidian_card, parent, false)
            val lp = v.layoutParams as ViewGroup.MarginLayoutParams
            lp.width = ViewGroup.LayoutParams.MATCH_PARENT
            lp.marginEnd = (10 * parent.resources.displayMetrics.density).toInt()
            lp.bottomMargin = (10 * parent.resources.displayMetrics.density).toInt()
            v.layoutParams = lp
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
            private var artJob: Job? = null

            fun bind(item: MediaLibraryItem) {
                title.text = item.title
                val mw = item as? MediaWrapper
                val isDir = mw?.type == MediaWrapper.TYPE_DIR
                val isAudio = !isDir && isAudioMedia(mw)
                val uriStr = mw?.uri?.toString() ?: ""
                val is3D = !isDir && !isAudio && StereoUiController.isLikely3DTitle("${item.title} $uriStr")

                when {
                    isAudio -> {
                        badge.text = "AUDIO"
                        badge.visibility = View.VISIBLE
                    }
                    is3D -> {
                        badge.text = "3D MVC"
                        badge.visibility = View.VISIBLE
                    }
                    isDir && uriStr.startsWith("smb://") -> {
                        badge.text = "SMB"
                        badge.visibility = View.VISIBLE
                    }
                    isDir -> {
                        badge.text = "FOLDER"
                        badge.visibility = View.VISIBLE
                    }
                    else -> badge.visibility = View.GONE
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
                    meta.text = if (isDir) (if (uriStr.startsWith("smb://")) "Network Share" else "Directory") else (item.description ?: "Media")
                    progress.visibility = View.GONE
                }

                artJob?.cancel()
                thumb.setImageDrawable(null)
                if (isDir) {
                    thumb.setBackgroundColor(Color.parseColor("#111B2B"))
                    thumb.scaleType = ImageView.ScaleType.CENTER_INSIDE
                    thumb.setImageResource(if (uriStr.startsWith("smb://")) R.drawable.ic_obsidian_network else R.drawable.ic_obsidian_folder)
                } else {
                    thumb.setBackgroundColor(Color.parseColor("#10151F"))
                    thumb.scaleType = ImageView.ScaleType.CENTER_CROP
                    val artMrl = item.artworkMrl
                    if (!artMrl.isNullOrBlank()) {
                        artJob = viewLifecycleOwner.lifecycleScope.launch {
                            val bmp: Bitmap? = withContext(Dispatchers.IO) {
                                try { AudioUtil.readCoverBitmap(artMrl, 320) } catch (_: Throwable) { null }
                            }
                            if (bmp != null) thumb.setImageBitmap(bmp)
                        }
                    }
                }

                itemView.setOnFocusChangeListener { v, hasFocus ->
                    v.animate().scaleX(if (hasFocus) 1.05f else 1.0f).scaleY(if (hasFocus) 1.05f else 1.0f).setDuration(110).start()
                    v.elevation = if (hasFocus) 10f else 0f
                    if (hasFocus) bindHero(item)
                }
                itemView.setOnClickListener { openItem(item, force2D = false) }
            }
        }
    }

    companion object {
        private const val ARG_IS_ROOT = "is_root"
        private const val ARG_MEDIALIB = "medialib"

        fun newInstance(category: Long, item: MediaWrapper?, isRoot: Boolean, medialib: Boolean = false): ObsidianBrowserFragment {
            return ObsidianBrowserFragment().apply {
                arguments = bundleOf(
                    CATEGORY to category,
                    ITEM to item,
                    ARG_IS_ROOT to isRoot,
                    ARG_MEDIALIB to medialib
                )
            }
        }
    }
}
