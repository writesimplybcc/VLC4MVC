package org.videolan.television.ui.preferences

import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import android.widget.Toast
import androidx.core.os.bundleOf
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import org.videolan.medialibrary.interfaces.Medialibrary
import org.videolan.resources.VLCInstance
import org.videolan.television.R
import org.videolan.tools.Settings
import org.videolan.tools.putSingle
import org.videolan.vlc.BuildConfig
import org.videolan.vlc.gui.DialogActivity
import org.videolan.vlc.gui.view.StereoUiController
import org.videolan.vlc.reloadLibrary

class ObsidianSettingsFragment : Fragment() {

    enum class Category(val title: String) {
        VIDEO("3D & Video"),
        AUDIO("Audio & Bitstream"),
        SUBTITLES("Subtitles"),
        PLAYBACK("Playback & History"),
        NETWORK("Network & Library"),
        ABOUT("About VLC4MVC")
    }

    sealed class SettingEntry {
        data class Toggle(
            val key: String,
            val title: String,
            val summary: String,
            val defaultVal: Boolean,
            val restartVlc: Boolean = false,
            val onChanged: ((Boolean) -> Unit)? = null
        ) : SettingEntry()

        data class Choice(
            val key: String,
            val title: String,
            val summary: String,
            val defaultVal: String,
            val options: List<Pair<String, String>>, // (value, displayLabel)
            val restartVlc: Boolean = false,
            val onChanged: ((String) -> Unit)? = null
        ) : SettingEntry()

        data class Action(
            val title: String,
            val summary: String,
            val badge: String,
            val onClick: () -> Unit
        ) : SettingEntry()

        data class Info(
            val title: String,
            val summary: String,
            val value: String
        ) : SettingEntry()
    }

    private lateinit var prefs: SharedPreferences
    private var activeCategory = Category.VIDEO

    private lateinit var btnBack: TextView
    private lateinit var btnToggle3d: TextView
    private lateinit var sectionTitle: TextView
    private lateinit var recycler: RecyclerView
    private lateinit var choiceScrim: View
    private lateinit var choiceTitle: TextView
    private lateinit var choiceSub: TextView
    private lateinit var choiceRecycler: RecyclerView

    private lateinit var catViews: Map<Category, TextView>
    private val settingsAdapter = SettingsAdapter()
    private val choiceAdapter = ChoiceAdapter()
    private var lastFocusedBeforeChoice: View? = null

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        return inflater.inflate(R.layout.tv_obsidian_settings, container, false)
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        prefs = Settings.getInstance(requireContext())

        btnBack = view.findViewById(R.id.settings_btn_back)
        btnToggle3d = view.findViewById(R.id.settings_btn_3d_toggle)
        sectionTitle = view.findViewById(R.id.settings_section_title)
        recycler = view.findViewById(R.id.settings_recycler)
        choiceScrim = view.findViewById(R.id.settings_choice_scrim)
        choiceTitle = view.findViewById(R.id.choice_title)
        choiceSub = view.findViewById(R.id.choice_subtitle)
        choiceRecycler = view.findViewById(R.id.choice_recycler)

        catViews = mapOf(
            Category.VIDEO to view.findViewById(R.id.cat_video),
            Category.AUDIO to view.findViewById(R.id.cat_audio),
            Category.SUBTITLES to view.findViewById(R.id.cat_subtitles),
            Category.PLAYBACK to view.findViewById(R.id.cat_playback),
            Category.NETWORK to view.findViewById(R.id.cat_network),
            Category.ABOUT to view.findViewById(R.id.cat_about)
        )

        recycler.layoutManager = LinearLayoutManager(requireContext())
        recycler.adapter = settingsAdapter
        choiceRecycler.layoutManager = LinearLayoutManager(requireContext())
        choiceRecycler.adapter = choiceAdapter

        btnBack.setOnClickListener {
            if (!closeChoiceIfOpen()) activity?.finish()
        }

        setup3DToggle()
        setupCategories()

        val initial = arguments?.getString(ARG_CATEGORY)
        val startCat = when (initial) {
            "about" -> Category.ABOUT
            "audio" -> Category.AUDIO
            "network" -> Category.NETWORK
            else -> Category.VIDEO
        }
        selectCategory(startCat)
        catViews[startCat]?.post { catViews[startCat]?.requestFocus() }
    }

    fun handleBack(): Boolean = closeChoiceIfOpen()

    private fun closeChoiceIfOpen(): Boolean {
        if (choiceScrim.visibility == View.VISIBLE) {
            choiceScrim.visibility = View.GONE
            lastFocusedBeforeChoice?.requestFocus()
            return true
        }
        return false
    }

    private fun setup3DToggle() {
        btnToggle3d.setOnClickListener {
            val mode = StereoUiController.toggleManual(requireContext())
            update3DToggleUi(mode)
        }
        StereoUiController.activeMode.observe(viewLifecycleOwner) { mode -> update3DToggleUi(mode) }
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

    private fun setupCategories() {
        catViews.forEach { (cat, tv) ->
            tv.setOnFocusChangeListener { v, hasFocus ->
                val t = v as TextView
                t.setTextColor(when {
                    hasFocus -> Color.parseColor("#0B0F17")
                    t.isSelected -> Color.parseColor("#FFFFFF")
                    else -> Color.parseColor("#94A3B8")
                })
                if (hasFocus && activeCategory != cat) {
                    selectCategory(cat)
                }
            }
            tv.setOnClickListener {
                selectCategory(cat)
                recycler.post { recycler.findViewHolderForAdapterPosition(0)?.itemView?.requestFocus() }
            }
        }
    }

    private fun selectCategory(cat: Category) {
        activeCategory = cat
        sectionTitle.text = cat.title.uppercase()
        catViews.forEach { (c, tv) ->
            tv.isSelected = (c == cat)
            tv.setTextColor(when {
                tv.hasFocus() -> Color.parseColor("#0B0F17")
                tv.isSelected -> Color.parseColor("#FFFFFF")
                else -> Color.parseColor("#94A3B8")
            })
        }
        settingsAdapter.submit(buildEntriesFor(cat))
    }

    private fun restartLibVlc() {
        val ctx = context ?: return
        lifecycleScope.launch(Dispatchers.IO) {
            try { VLCInstance.restart() } catch (_: Throwable) {}
        }
        Toast.makeText(ctx, "Saved — engine updated", Toast.LENGTH_SHORT).show()
    }

    private fun buildEntriesFor(cat: Category): List<SettingEntry> = when (cat) {
        Category.VIDEO -> listOf(
            SettingEntry.Choice(
                key = "vlc4mvc_output_mode",
                title = "3D Output Format",
                summary = "Stereoscopic output layout for 3D MVC video and 3D UI projection",
                defaultVal = "3",
                options = listOf(
                    "3" to "Half-TAB 4K (Top/Bottom · Recommended)",
                    "2" to "Half-SBS 4K (Side-by-Side)",
                    "1" to "Full-TAB (1920×2160)",
                    "0" to "Full-SBS (3840×1080)",
                    "5" to "Half-TAB (1080p)",
                    "4" to "Half-SBS (1080p)",
                    "6" to "2D Base View Only",
                    "7" to "Anaglyph Red/Cyan 3D"
                ),
                restartVlc = true,
                onChanged = { newVal ->
                    StereoUiController.updatePreferredOutputMode(requireContext(), newVal.toIntOrNull() ?: 3)
                    update3DToggleUi(StereoUiController.currentMode)
                }
            ),
            SettingEntry.Toggle(
                key = "vlc4mvc_swap_eyes",
                title = "Swap Left / Right Eyes",
                summary = "Invert stereoscopic eye order if depth appears reversed",
                defaultVal = false,
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "vlc4mvc_hw_base",
                title = "Hybrid NVDEC Hardware Base-View",
                summary = "Use NVIDIA Shield NVDEC for Base View + CPU for MVC Dependent View (smooth 24p)",
                defaultVal = true,
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "video_match_frame_rate",
                title = "Match Display Frame Rate",
                summary = "Automatically switch HDMI output to 23.976 Hz / 24 Hz to match movie frame rate",
                defaultVal = false
            ),
            SettingEntry.Choice(
                key = "hardware_acceleration",
                title = "Hardware Acceleration (2D Streams)",
                summary = "Hardware decoding mode for standard 2D H.264 / HEVC videos",
                defaultVal = "-1",
                options = listOf(
                    "-1" to "Automatic",
                    "2" to "Full Acceleration",
                    "1" to "Decoding Acceleration",
                    "0" to "Disabled (Software)"
                ),
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "always_fast_seek",
                title = "Fast Keyframe Seeking",
                summary = "Jump instantly to nearest keyframe when scrubbing large 4K / 3D remuxes",
                defaultVal = false
            )
        )

        Category.AUDIO -> listOf(
            SettingEntry.Toggle(
                key = "audio_digital_output",
                title = "Digital Audio Passthrough (Bitstream)",
                summary = "Pass Dolby Atmos TrueHD, DTS-HD MA, AC-3, and DTS directly to your AVR over HDMI",
                defaultVal = true,
                restartVlc = true
            ),
            SettingEntry.Choice(
                key = "aout",
                title = "Audio Output Engine",
                summary = "AudioTrack is required on NVIDIA Shield for lossless Atmos & DTS-HD MA passthrough",
                defaultVal = "0",
                options = listOf(
                    "0" to "AudioTrack (Recommended for Shield)",
                    "1" to "OpenSL ES"
                ),
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "enable_time_stretching_audio",
                title = "Audio Time-Stretching",
                summary = "Keep natural pitch when changing playback speed (disable for purist bitstream)",
                defaultVal = false,
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "audio_ducking",
                title = "Audio Ducking on Notifications",
                summary = "Lower volume briefly during system alerts",
                defaultVal = true
            )
        )

        Category.SUBTITLES -> listOf(
            SettingEntry.Toggle(
                key = "subtitles_autoload",
                title = "Auto-Load Subtitles",
                summary = "Automatically detect and load matching external .srt / .ass subtitles",
                defaultVal = true
            ),
            SettingEntry.Choice(
                key = "vlc4mvc_sub_scale",
                title = "Subtitles Size (SUP / 3D Scale)",
                summary = "Live scale for Blu-ray SUP/PGS and text subtitles (also adjustable during playback)",
                defaultVal = "100",
                options = listOf(
                    "50" to "50% (Tiny)",
                    "60" to "60% (Ultra-Compact)",
                    "70" to "70% (Small)",
                    "80" to "80% (Compact)",
                    "90" to "90% (Slightly Smaller)",
                    "100" to "100% (Normal)",
                    "110" to "110% (Slightly Larger)",
                    "120" to "120% (Large)",
                    "130" to "130% (Extra Large)",
                    "140" to "140% (Huge)",
                    "150" to "150% (Giant)",
                    "175" to "175% (Max+)",
                    "200" to "200% (Double)"
                ),
                onChanged = { v ->
                    try { android.system.Os.setenv("VLC4MVC_SUB_SCALE", v, true) } catch (_: Throwable) {}
                }
            ),
            SettingEntry.Choice(
                key = "subtitles_size",
                title = "Subtitle Text Font Size",
                summary = "Base FreeType font size for SRT/ASS text subtitles",
                defaultVal = "16",
                options = listOf(
                    "19" to "Small",
                    "16" to "Normal",
                    "13" to "Large",
                    "10" to "Extra Large"
                ),
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "subtitles_bold",
                title = "Bold Subtitle Font",
                summary = "Improves subtitle readability through active 3D shutter glasses",
                defaultVal = false,
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "subtitles_shadow",
                title = "Subtitle Drop Shadow",
                summary = "Draw a crisp dark outline behind subtitle text",
                defaultVal = true,
                restartVlc = true
            ),
            SettingEntry.Toggle(
                key = "subtitles_background",
                title = "Subtitle Dark Background Box",
                summary = "Add a translucent dark backdrop behind text subtitles",
                defaultVal = false,
                restartVlc = true
            )
        )

        Category.PLAYBACK -> listOf(
            SettingEntry.Choice(
                key = "video_confirm_resume",
                title = "Resume Played Videos",
                summary = "Behavior when reopening a movie you stopped partway through",
                defaultVal = "0",
                options = listOf(
                    "0" to "Always Resume",
                    "2" to "Ask Every Time",
                    "1" to "Start From Beginning"
                )
            ),
            SettingEntry.Choice(
                key = "video_jump_delay",
                title = "D-Pad Left/Right Jump Interval",
                summary = "Seconds skipped when pressing Left or Right during playback",
                defaultVal = "10",
                options = listOf(
                    "5" to "5 seconds",
                    "10" to "10 seconds",
                    "15" to "15 seconds",
                    "30" to "30 seconds"
                )
            ),
            SettingEntry.Toggle(
                key = "playback_history",
                title = "Save Playback History",
                summary = "Keep recently watched 3D movies on the Obsidian Home shelf & History tab",
                defaultVal = true
            ),
            SettingEntry.Action(
                title = "Clear Playback History",
                summary = "Remove all watched history entries from VLC4MVC",
                badge = "CLEAR",
                onClick = {
                    showChoiceOverlay(
                        title = "Clear Playback History?",
                        subtitle = "This removes recent movies from the History shelf.",
                        options = listOf("confirm" to "Yes — Clear History", "cancel" to "Cancel"),
                        currentVal = ""
                    ) { chosen ->
                        if (chosen == "confirm") {
                            lifecycleScope.launch(Dispatchers.IO) {
                                Medialibrary.getInstance().clearHistory(Medialibrary.HISTORY_TYPE_LOCAL)
                                Medialibrary.getInstance().clearHistory(Medialibrary.HISTORY_TYPE_NETWORK)
                            }
                            Toast.makeText(requireContext(), "Playback history cleared", Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            )
        )

        Category.NETWORK -> listOf(
            SettingEntry.Action(
                title = "Add SMB / Network Server",
                summary = "Save a TrueNAS, Windows SMB, FTP, or NFS server directly to your Favorites",
                badge = "+ ADD",
                onClick = {
                    startActivity(Intent(requireContext(), DialogActivity::class.java).setAction(DialogActivity.KEY_SERVER))
                }
            ),
            SettingEntry.Toggle(
                key = "auto_rescan",
                title = "Auto-Rescan Media Library",
                summary = "Refresh local and indexed movie folders automatically at launch",
                defaultVal = true
            ),
            SettingEntry.Toggle(
                key = "browser_show_hidden_files",
                title = "Show Hidden Files & Folders",
                summary = "Display dot-files when browsing SMB and USB directories",
                defaultVal = false
            ),
            SettingEntry.Action(
                title = "Rescan Media Library Now",
                summary = "Trigger an immediate scan for newly added movies",
                badge = "RESCAN",
                onClick = {
                    requireContext().reloadLibrary()
                    Toast.makeText(requireContext(), "Media library rescan started", Toast.LENGTH_SHORT).show()
                }
            )
        )

        Category.ABOUT -> listOf(
            SettingEntry.Info(
                title = "VLC4MVC Cinema (Android TV)",
                summary = "Full-resolution stereoscopic H.264 MVC 3D player with Obsidian Cinema Wall UI",
                value = "v${BuildConfig.VLC_VERSION_NAME}"
            ),
            SettingEntry.Info(
                title = "3D MVC Decode Engine",
                summary = "Native edge264-mvc + Tier-2 Hybrid NVDEC Base-View Acceleration",
                value = "ACTIVE"
            ),
            SettingEntry.Info(
                title = "3D UI Rendering Pipeline",
                summary = "Native 4K (3840×2160) Hardware SurfaceView Stereoscopic Projection (TAB / SBS)",
                value = StereoUiController.currentMode.name
            ),
            SettingEntry.Info(
                title = "Device Hardware",
                summary = "${Build.MANUFACTURER} ${Build.MODEL} · Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
                value = "ARM64"
            ),
            SettingEntry.Info(
                title = "Credits",
                summary = "Imagined by writesimplybcc · Powered by VideoLAN VLC & edge264-mvc",
                value = "GPLv3"
            )
        )
    }

    private fun showChoiceOverlay(
        title: String,
        subtitle: String,
        options: List<Pair<String, String>>,
        currentVal: String,
        onPicked: (String) -> Unit
    ) {
        lastFocusedBeforeChoice = activity?.currentFocus
        choiceTitle.text = title
        choiceSub.text = subtitle
        choiceAdapter.submit(options, currentVal) { chosen ->
            choiceScrim.visibility = View.GONE
            onPicked(chosen)
            settingsAdapter.notifyDataSetChanged()
            lastFocusedBeforeChoice?.requestFocus()
        }
        choiceScrim.visibility = View.VISIBLE
        val selIdx = options.indexOfFirst { it.first == currentVal }.coerceAtLeast(0)
        choiceRecycler.post {
            choiceRecycler.scrollToPosition(selIdx)
            choiceRecycler.post {
                choiceRecycler.findViewHolderForAdapterPosition(selIdx)?.itemView?.requestFocus()
            }
        }
    }

    private inner class SettingsAdapter : RecyclerView.Adapter<SettingsAdapter.VH>() {
        private val items = ArrayList<SettingEntry>()

        fun submit(newItems: List<SettingEntry>) {
            items.clear()
            items.addAll(newItems)
            notifyDataSetChanged()
        }

        override fun getItemCount() = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.tv_obsidian_setting_row, parent, false)
            return VH(v)
        }

        override fun onBindViewHolder(holder: VH, position: Int) {
            holder.bind(items[position])
        }

        inner class VH(view: View) : RecyclerView.ViewHolder(view) {
            private val title: TextView = view.findViewById(R.id.row_title)
            private val summary: TextView = view.findViewById(R.id.row_summary)
            private val value: TextView = view.findViewById(R.id.row_value)

            fun bind(entry: SettingEntry) {
                when (entry) {
                    is SettingEntry.Toggle -> {
                        val cur = prefs.getBoolean(entry.key, entry.defaultVal)
                        title.text = entry.title
                        summary.text = entry.summary
                        value.text = if (cur) "ON" else "OFF"
                        value.setTextColor(if (cur) Color.parseColor("#7DD3FC") else Color.parseColor("#94A3B8"))
                        itemView.setOnClickListener {
                            val next = !prefs.getBoolean(entry.key, entry.defaultVal)
                            prefs.putSingle(entry.key, next)
                            entry.onChanged?.invoke(next)
                            if (entry.restartVlc) restartLibVlc()
                            notifyItemChanged(bindingAdapterPosition)
                        }
                    }
                    is SettingEntry.Choice -> {
                        val cur = prefs.getString(entry.key, entry.defaultVal) ?: entry.defaultVal
                        val curLabel = entry.options.firstOrNull { it.first == cur }?.second ?: cur
                        title.text = entry.title
                        summary.text = entry.summary
                        value.text = curLabel.substringBefore(" (")
                        value.setTextColor(Color.parseColor("#7DD3FC"))
                        itemView.setOnClickListener {
                            showChoiceOverlay(entry.title, entry.summary, entry.options, cur) { picked ->
                                prefs.putSingle(entry.key, picked)
                                entry.onChanged?.invoke(picked)
                                if (entry.restartVlc) restartLibVlc()
                            }
                        }
                    }
                    is SettingEntry.Action -> {
                        title.text = entry.title
                        summary.text = entry.summary
                        value.text = entry.badge
                        value.setTextColor(Color.parseColor("#FCD34D"))
                        itemView.setOnClickListener { entry.onClick() }
                    }
                    is SettingEntry.Info -> {
                        title.text = entry.title
                        summary.text = entry.summary
                        value.text = entry.value
                        value.setTextColor(Color.parseColor("#CBD5E1"))
                        itemView.setOnClickListener(null)
                    }
                }
            }
        }
    }

    private inner class ChoiceAdapter : RecyclerView.Adapter<ChoiceAdapter.VH>() {
        private val options = ArrayList<Pair<String, String>>()
        private var currentVal = ""
        private var callback: ((String) -> Unit)? = null

        fun submit(list: List<Pair<String, String>>, current: String, cb: (String) -> Unit) {
            options.clear()
            options.addAll(list)
            currentVal = current
            callback = cb
            notifyDataSetChanged()
        }

        override fun getItemCount() = options.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context).inflate(R.layout.tv_obsidian_choice_row, parent, false)
            return VH(v)
        }

        override fun onBindViewHolder(holder: VH, position: Int) {
            val (v, label) = options[position]
            holder.label.text = label
            holder.check.visibility = if (v == currentVal) View.VISIBLE else View.GONE
            holder.itemView.setOnClickListener { callback?.invoke(v) }
        }

        inner class VH(view: View) : RecyclerView.ViewHolder(view) {
            val label: TextView = view.findViewById(R.id.choice_label)
            val check: TextView = view.findViewById(R.id.choice_check)
        }
    }

    companion object {
        const val ARG_CATEGORY = "obsidian_settings_category"

        fun newInstance(category: String? = null) = ObsidianSettingsFragment().apply {
            arguments = bundleOf(ARG_CATEGORY to category)
        }
    }
}
