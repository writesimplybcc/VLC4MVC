package org.videolan.vlc.gui.video

import android.graphics.Color
import android.system.Os
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.TextView
import android.widget.Toast
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import org.videolan.medialibrary.Tools
import org.videolan.resources.VLCOptions
import org.videolan.tools.Settings
import org.videolan.tools.putSingle
import org.videolan.vlc.R
import org.videolan.vlc.gui.view.StereoUiController

/**
 * 1/6-Height Horizontal Bottom Quick-Control Dock + Lower-Middle Quick Settings Popup.
 * Lives directly inside VideoPlayerActivity's StereoFrameLayout so it renders natively
 * in 2D, 3D TAB, or 3D SBS with full D-Pad support.
 */
class HorizontalQuickDockController(
    private val player: VideoPlayerActivity,
    private val hostContainer: FrameLayout
) {
    enum class DockTab { AUDIO, SUBTITLES, CHAPTERS, THREE_D }

    private data class DockItem(
        val id: String,
        val title: String,
        val subtitle: String,
        val isSelected: Boolean,
        val onClick: () -> Unit
    )

    private var rootView: View? = null
    private var quickPopup: View? = null
    private var recycler: RecyclerView? = null
    private var tabAudio: TextView? = null
    private var tabSubtitles: TextView? = null
    private var tabChapters: TextView? = null
    private var tab3D: TextView? = null
    private var tabMore: TextView? = null
    private var tabStop: TextView? = null
    private var status3DPill: TextView? = null

    private var qs3dUiToggle: TextView? = null
    private var qsModeTab: TextView? = null
    private var qsModeSbs: TextView? = null
    private var qsMode2d: TextView? = null
    private var qsSwapEyes: TextView? = null
    private var qsPassthrough: TextView? = null
    private var qsDelayMinus: TextView? = null
    private var qsDelayPlus: TextView? = null
    private var qsDelayReset: TextView? = null
    private var qsStopExit: TextView? = null
    private var qsSubOff: TextView? = null
    private var qsVlcMore: TextView? = null
    private var qsSubSizeMinus: TextView? = null
    private var qsSubSizeReset: TextView? = null
    private var qsSubSizePlus: TextView? = null

    private var activeTab: DockTab = DockTab.AUDIO
    private val adapter = DockItemAdapter()

    fun isShowing(): Boolean = hostContainer.visibility == View.VISIBLE

    fun isPopupShowing(): Boolean = quickPopup?.visibility == View.VISIBLE

    fun show(initialTab: DockTab = DockTab.AUDIO) {
        ensureInflated()
        // Hide standard HUD if open so the 1/6 dock stays clean and unobstructed
        if (player.isShowing) {
            player.overlayDelegate.hideOverlay(true)
        }
        activeTab = initialTab
        quickPopup?.visibility = View.GONE
        hostContainer.visibility = View.VISIBLE
        refreshState()
        recycler?.post {
            val targetIdx = adapter.selectedIndex.coerceAtLeast(0)
            recycler?.scrollToPosition(targetIdx)
            recycler?.post {
                val vh = recycler?.findViewHolderForAdapterPosition(targetIdx)
                if (vh != null) vh.itemView.requestFocus() else tabAudio?.requestFocus()
            }
        }
    }

    fun showWithMorePopup() {
        show(DockTab.AUDIO)
        if (quickPopup?.visibility != View.VISIBLE) {
            toggleQuickSettingsPopup()
        }
    }

    fun hideAll() {
        quickPopup?.visibility = View.GONE
        hostContainer.visibility = View.GONE
    }

    fun handleBack(): Boolean {
        if (!isShowing()) return false
        if (isPopupShowing()) {
            quickPopup?.visibility = View.GONE
            tabMore?.requestFocus()
            return true
        }
        hideAll()
        return true
    }

    fun refreshState() {
        if (rootView == null) return
        val service = player.service
        val audioCount = service?.audioTracks?.size ?: 0
        val subCount = service?.spuTracks?.size ?: 0
        val chCount = service?.getChapters(-1)?.size ?: 0

        tabAudio?.text = if (audioCount > 0) "Audio ($audioCount)" else "Audio"
        tabSubtitles?.text = if (subCount > 0) "Subtitles ($subCount)" else "Subtitles"
        tabChapters?.text = if (chCount > 0) "Chapters ($chCount)" else "Chapters"

        updateTabVisuals()
        update3DPill()
        updateQuickSettingsPopupState()
        populateItemsForActiveTab()
    }

    private fun ensureInflated() {
        if (rootView != null) return
        val v = LayoutInflater.from(player).inflate(R.layout.player_horizontal_dock, hostContainer, false)
        hostContainer.removeAllViews()
        hostContainer.addView(v)
        rootView = v

        quickPopup = v.findViewById(R.id.quick_settings_popup)
        recycler = v.findViewById(R.id.dock_items_recycler)
        tabAudio = v.findViewById(R.id.tab_audio)
        tabSubtitles = v.findViewById(R.id.tab_subtitles)
        tabChapters = v.findViewById(R.id.tab_chapters)
        tab3D = v.findViewById(R.id.tab_3d)
        tabMore = v.findViewById(R.id.tab_more)
        tabStop = v.findViewById(R.id.tab_stop)
        status3DPill = v.findViewById(R.id.dock_3d_status_pill)

        qs3dUiToggle = v.findViewById(R.id.qs_3d_ui_toggle)
        qsModeTab = v.findViewById(R.id.qs_mode_tab)
        qsModeSbs = v.findViewById(R.id.qs_mode_sbs)
        qsMode2d = v.findViewById(R.id.qs_mode_2d)
        qsSwapEyes = v.findViewById(R.id.qs_swap_eyes)
        qsPassthrough = v.findViewById(R.id.qs_passthrough)
        qsDelayMinus = v.findViewById(R.id.qs_delay_minus)
        qsDelayPlus = v.findViewById(R.id.qs_delay_plus)
        qsDelayReset = v.findViewById(R.id.qs_delay_reset)
        qsStopExit = v.findViewById(R.id.qs_stop_exit)
        qsSubOff = v.findViewById(R.id.qs_sub_off)
        qsVlcMore = v.findViewById(R.id.qs_vlc_more)
        qsSubSizeMinus = v.findViewById(R.id.qs_sub_size_minus)
        qsSubSizeReset = v.findViewById(R.id.qs_sub_size_reset)
        qsSubSizePlus = v.findViewById(R.id.qs_sub_size_plus)

        recycler?.layoutManager = LinearLayoutManager(player, LinearLayoutManager.HORIZONTAL, false)
        recycler?.adapter = adapter

        val tabFocusUpdater = View.OnFocusChangeListener { tv, hasFocus ->
            if (tv is TextView) {
                tv.setTextColor(when {
                    hasFocus -> Color.parseColor("#090D14")
                    tv.isSelected -> Color.WHITE
                    else -> Color.parseColor("#94A3B8")
                })
            }
        }
        listOfNotNull(tabAudio, tabSubtitles, tabChapters, tab3D, tabMore).forEach {
            it.onFocusChangeListener = tabFocusUpdater
        }

        tabAudio?.setOnClickListener { selectTab(DockTab.AUDIO) }
        tabSubtitles?.setOnClickListener { selectTab(DockTab.SUBTITLES) }
        tabChapters?.setOnClickListener { selectTab(DockTab.CHAPTERS) }
        tab3D?.setOnClickListener { selectTab(DockTab.THREE_D) }
        tabMore?.setOnClickListener { toggleQuickSettingsPopup() }
        tabStop?.setOnClickListener { player.stopPlaybackAndExit() }
        status3DPill?.setOnClickListener {
            StereoUiController.toggleManual(player)
            update3DPill()
            updateQuickSettingsPopupState()
        }

        // Quick Settings Popup actions (anchored directly on top of the 1/6 dock)
        qs3dUiToggle?.setOnClickListener {
            StereoUiController.toggleManual(player)
            update3DPill()
            updateQuickSettingsPopupState()
        }
        qsModeTab?.setOnClickListener { apply3DOutputMode(3, "Half-TAB 4K") }
        qsModeSbs?.setOnClickListener { apply3DOutputMode(2, "Half-SBS 4K") }
        qsMode2d?.setOnClickListener { apply3DOutputMode(6, "2D Base View") }
        qsSwapEyes?.setOnClickListener { toggleSwapEyes() }
        qsPassthrough?.setOnClickListener { togglePassthrough() }
        qsDelayMinus?.setOnClickListener { adjustAudioDelay(-50000L) }
        qsDelayPlus?.setOnClickListener { adjustAudioDelay(50000L) }
        qsDelayReset?.setOnClickListener {
            player.service?.setAudioDelay(0L)
            updateQuickSettingsPopupState()
        }
        qsStopExit?.setOnClickListener { player.stopPlaybackAndExit() }
        qsSubOff?.setOnClickListener {
            player.service?.setSpuTrack("-1")
            refreshState()
            Toast.makeText(player, "Subtitles Off", Toast.LENGTH_SHORT).show()
        }
        qsVlcMore?.setOnClickListener {
            hideAll()
            player.showAdvancedOptions()
        }
        qsSubSizeMinus?.setOnClickListener { adjustSubtitleSize(-10) }
        qsSubSizePlus?.setOnClickListener { adjustSubtitleSize(10) }
        qsSubSizeReset?.setOnClickListener { setSubtitleSize(100) }
    }

    private fun selectTab(tab: DockTab) {
        activeTab = tab
        quickPopup?.visibility = View.GONE
        updateTabVisuals()
        populateItemsForActiveTab()
        recycler?.post {
            val idx = adapter.selectedIndex.coerceAtLeast(0)
            recycler?.scrollToPosition(idx)
            recycler?.post {
                recycler?.findViewHolderForAdapterPosition(idx)?.itemView?.requestFocus()
            }
        }
    }

    private fun toggleQuickSettingsPopup() {
        val popup = quickPopup ?: return
        if (popup.visibility == View.VISIBLE) {
            popup.visibility = View.GONE
            tabMore?.requestFocus()
        } else {
            updateQuickSettingsPopupState()
            popup.visibility = View.VISIBLE
            popup.post { qs3dUiToggle?.requestFocus() }
        }
    }

    private fun updateTabVisuals() {
        tabAudio?.isSelected = activeTab == DockTab.AUDIO
        tabSubtitles?.isSelected = activeTab == DockTab.SUBTITLES
        tabChapters?.isSelected = activeTab == DockTab.CHAPTERS
        tab3D?.isSelected = activeTab == DockTab.THREE_D
        tabMore?.isSelected = isPopupShowing()

        listOfNotNull(tabAudio, tabSubtitles, tabChapters, tab3D, tabMore).forEach { tv ->
            tv.setTextColor(when {
                tv.hasFocus() -> Color.parseColor("#090D14")
                tv.isSelected -> Color.WHITE
                else -> Color.parseColor("#94A3B8")
            })
        }
    }

    private fun update3DPill() {
        val mode = StereoUiController.currentMode
        val fmt = StereoUiController.getFormatShortLabel(player)
        status3DPill?.text = if (mode == StereoUiController.StereoMode.OFF) {
            "3D UI: OFF ($fmt)"
        } else {
            "3D UI: ON · $fmt"
        }
    }

    private fun updateQuickSettingsPopupState() {
        val prefs = Settings.getInstance(player)
        val outMode = (prefs.getString(StereoUiController.PREF_OUTPUT_MODE, "0") ?: "0").toIntOrNull() ?: 0
        val swap = prefs.getBoolean("vlc4mvc_swap_eyes", false)
        val pt = VLCOptions.isAudioDigitalOutputEnabled(prefs)
        val delayMs = (player.service?.audioDelay ?: 0L) / 1000L

        val mode = StereoUiController.currentMode
        qs3dUiToggle?.text = if (mode == StereoUiController.StereoMode.OFF) "3D UI: OFF" else "● 3D UI: ${mode.name}"
        qs3dUiToggle?.isSelected = mode != StereoUiController.StereoMode.OFF
        qsModeTab?.isSelected = outMode in listOf(1, 3, 5)
        qsModeSbs?.isSelected = outMode in listOf(0, 2, 4)
        qsMode2d?.isSelected = outMode == 6
        qsSwapEyes?.isSelected = swap
        qsSwapEyes?.text = if (swap) "● Eyes Swapped" else "Swap Eyes"
        qsPassthrough?.isSelected = pt
        qsPassthrough?.text = if (pt) "● Passthrough: ON" else "Passthrough: OFF"
        qsDelayReset?.text = "${delayMs} ms"
        val subScale = (prefs.getString("vlc4mvc_sub_scale", "100") ?: "100").toIntOrNull() ?: 100
        qsSubSizeReset?.text = "${subScale}%"
        qsSubSizeReset?.isSelected = subScale != 100
    }

    private fun populateItemsForActiveTab() {
        val service = player.service
        val list = ArrayList<DockItem>()

        when (activeTab) {
            DockTab.AUDIO -> {
                val curId = service?.audioTrack ?: "-1"
                val tracks = service?.audioTracks
                if (tracks != null && tracks.isNotEmpty()) {
                    for (t in tracks) {
                        val tid = t.getId()
                        val name = t.getName().ifBlank { "Track $tid" }
                        val sel = (tid == curId)
                        list.add(DockItem(tid, name, if (sel) "Active Audio Track" else "Select audio track", sel) {
                            service.setAudioTrack(tid)
                            refreshState()
                        })
                    }
                } else {
                    list.add(DockItem("none", "No Audio Tracks", "Unavailable", false) {})
                }
            }
            DockTab.SUBTITLES -> {
                val curId = service?.spuTrack ?: "-1"
                val offSel = (curId == "-1" || curId.isBlank())
                list.add(DockItem("-1", "Subtitles Off", if (offSel) "Currently Disabled" else "Disable subtitles", offSel) {
                    service?.setSpuTrack("-1")
                    refreshState()
                })
                service?.spuTracks?.forEach { t ->
                    val tid = t.getId()
                    val name = t.getName().ifBlank { "Subtitle $tid" }
                    val sel = (tid == curId)
                    list.add(DockItem(tid, name, if (sel) "Active Subtitle" else "Enable subtitle", sel) {
                        service.setSpuTrack(tid)
                        refreshState()
                    })
                }
            }
            DockTab.CHAPTERS -> {
                val chapters = service?.getChapters(-1)
                val curIdx = service?.chapterIdx ?: -1
                if (chapters != null && chapters.isNotEmpty()) {
                    for (i in chapters.indices) {
                        val ch = chapters[i]
                        val title = ch.name?.takeIf { it.isNotBlank() } ?: "Chapter ${i + 1}"
                        val timeStr = Tools.millisToString(ch.timeOffset)
                        val sel = (i == curIdx)
                        list.add(DockItem("ch_$i", "Ch ${i + 1} · $title", timeStr, sel) {
                            service.chapterIdx = i
                            player.overlayDelegate.updateChapterNotches()
                            refreshState()
                        })
                    }
                } else {
                    list.add(DockItem("noch", "No Chapters", "This file has no chapter markers", false) {})
                }
            }
            DockTab.THREE_D -> {
                val prefs = Settings.getInstance(player)
                val curMode = (prefs.getString(StereoUiController.PREF_OUTPUT_MODE, "0") ?: "0").toIntOrNull() ?: 0
                val swap = prefs.getBoolean("vlc4mvc_swap_eyes", false)
                val uiOn = StereoUiController.currentMode != StereoUiController.StereoMode.OFF

                list.add(DockItem("ui_3d", if (uiOn) "3D UI: ON (${StereoUiController.currentMode.name})" else "3D UI: OFF", "Toggle stereoscopic menu UI", uiOn) {
                    StereoUiController.toggleManual(player)
                    refreshState()
                })
                val modes = listOf(
                    Triple(3, "Half-TAB (4K)", "3840×2160 Top/Bottom"),
                    Triple(2, "Half-SBS (4K)", "3840×2160 Side-by-Side"),
                    Triple(5, "Half-TAB (1080p)", "1920×1080 Top/Bottom"),
                    Triple(4, "Half-SBS (1080p)", "1920×1080 Side-by-Side"),
                    Triple(1, "Full-TAB", "1920×2160 Top/Bottom"),
                    Triple(0, "Full-SBS", "3840×1080 Side-by-Side"),
                    Triple(6, "2D Base View Only", "Standard 2D playback")
                )
                for ((mVal, mName, mDesc) in modes) {
                    list.add(DockItem("mode_$mVal", mName, mDesc, curMode == mVal) {
                        apply3DOutputMode(mVal, mName)
                    })
                }
                list.add(DockItem("swap", if (swap) "Eyes Swapped (R/L)" else "Swap Eyes (L/R)", "Invert stereoscopic eyes", swap) {
                    toggleSwapEyes()
                })
            }
        }
        adapter.submit(list)
    }

    private fun apply3DOutputMode(modeVal: Int, label: String) {
        StereoUiController.force2DForNextPlayback = (modeVal == 6)
        VLCOptions.force2DNextMedia = (modeVal == 6)
        StereoUiController.updatePreferredOutputMode(player, modeVal)
        Toast.makeText(player, "3D Format set to $label (applies on next play/reload)", Toast.LENGTH_SHORT).show()
        refreshState()
    }

    private fun toggleSwapEyes() {
        val prefs = Settings.getInstance(player)
        val next = !prefs.getBoolean("vlc4mvc_swap_eyes", false)
        prefs.putSingle("vlc4mvc_swap_eyes", next)
        Toast.makeText(player, if (next) "3D Eyes Swapped (applies on reload)" else "3D Eyes Normal", Toast.LENGTH_SHORT).show()
        refreshState()
    }

    private fun togglePassthrough() {
        val prefs = Settings.getInstance(player)
        val next = !VLCOptions.isAudioDigitalOutputEnabled(prefs)
        if (player.service?.setAudioDigitalOutputEnabled(next) == true) {
            VLCOptions.setAudioDigitalOutputEnabled(prefs, next)
            Toast.makeText(player, if (next) "Audio Passthrough ON" else "Audio Passthrough OFF", Toast.LENGTH_SHORT).show()
        }
        updateQuickSettingsPopupState()
    }

    private fun adjustAudioDelay(deltaUs: Long) {
        val service = player.service ?: return
        val next = service.audioDelay + deltaUs
        service.setAudioDelay(next)
        updateQuickSettingsPopupState()
    }

    private fun adjustSubtitleSize(deltaPct: Int) {
        val prefs = Settings.getInstance(player)
        val cur = (prefs.getString("vlc4mvc_sub_scale", "100") ?: "100").toIntOrNull() ?: 100
        val next = (cur + deltaPct).coerceIn(50, 200)
        setSubtitleSize(next)
    }

    private fun setSubtitleSize(scalePct: Int) {
        val clamped = scalePct.coerceIn(50, 200)
        val prefs = Settings.getInstance(player)
        prefs.putSingle("vlc4mvc_sub_scale", clamped.toString())
        try {
            Os.setenv("VLC4MVC_SUB_SCALE", clamped.toString(), true)
        } catch (_: Throwable) {}
        updateQuickSettingsPopupState()
    }

    private inner class DockItemAdapter : RecyclerView.Adapter<DockItemAdapter.VH>() {
        private val items = ArrayList<DockItem>()
        var selectedIndex: Int = 0
            private set

        fun submit(newItems: List<DockItem>) {
            items.clear()
            items.addAll(newItems)
            selectedIndex = items.indexOfFirst { it.isSelected }.coerceAtLeast(0)
            notifyDataSetChanged()
        }

        override fun getItemCount() = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.player_dock_item_card, parent, false)
            return VH(v)
        }

        override fun onBindViewHolder(holder: VH, position: Int) {
            holder.bind(items[position])
        }

        inner class VH(view: View) : RecyclerView.ViewHolder(view) {
            private val dot: View = view.findViewById(R.id.dock_card_dot)
            private val title: TextView = view.findViewById(R.id.dock_card_title)
            private val sub: TextView = view.findViewById(R.id.dock_card_sub)

            fun bind(item: DockItem) {
                title.text = item.title
                sub.text = item.subtitle
                dot.visibility = if (item.isSelected) View.VISIBLE else View.GONE
                itemView.isSelected = item.isSelected
                itemView.setOnClickListener { item.onClick() }
            }
        }
    }
}
