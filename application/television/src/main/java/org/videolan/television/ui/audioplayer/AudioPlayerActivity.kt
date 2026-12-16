package org.videolan.television.ui.audioplayer

import android.annotation.TargetApi
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.support.v4.media.session.PlaybackStateCompat
import android.view.KeyEvent
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.SeekBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.flow.launchIn
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.videolan.libvlc.MediaPlayer
import org.videolan.libvlc.interfaces.IMedia
import org.videolan.medialibrary.Tools
import org.videolan.medialibrary.interfaces.media.MediaWrapper
import org.videolan.resources.util.parcelableList
import org.videolan.television.R
import org.videolan.television.ui.browser.BaseTvActivity
import org.videolan.tools.Settings
import org.videolan.tools.putSingle
import org.videolan.vlc.PlaybackService
import org.videolan.vlc.gui.helpers.AudioUtil
import org.videolan.vlc.gui.helpers.MediaComparators
import org.videolan.vlc.gui.helpers.UiTools
import org.videolan.vlc.media.MediaUtils
import org.videolan.vlc.media.PlaylistManager
import org.videolan.vlc.viewmodels.PlayerState
import org.videolan.vlc.viewmodels.PlaylistModel

/**
 * Obsidian Cinema Audio Player for Android TV (3D-safe via BaseTvActivity).
 *
 * Features:
 * - Always-visible D-Pad transport controls: Previous, Play/Pause, Stop, Next, Shuffle, Repeat
 * - Interactive seekbar with elapsed / total timestamps
 * - Real-time 60fps native FFT audio visualizer (Spectrum, Waveform, Orbital, Off)
 * - Auto-populated Folder Queue with instant track switching
 */
@TargetApi(Build.VERSION_CODES.JELLY_BEAN_MR1)
class AudioPlayerActivity : BaseTvActivity(), PlaybackService.Callback {

    private lateinit var model: PlaylistModel
    private lateinit var queueAdapter: QueueAdapter

    private lateinit var backdropView: ImageView
    private lateinit var albumCoverView: ImageView
    private lateinit var titleView: TextView
    private lateinit var artistView: TextView
    private lateinit var formatMetaView: TextView
    private lateinit var trackCounterView: TextView
    private lateinit var queueCountView: TextView
    private lateinit var queueRecycler: RecyclerView
    private lateinit var visualizerView: ObsidianVisualizerView
    private lateinit var seekBar: SeekBar
    private lateinit var timeElapsedView: TextView
    private lateinit var timeTotalView: TextView

    private lateinit var btnBack: TextView
    private lateinit var btnVizTop: TextView
    private lateinit var btnShuffle: TextView
    private lateinit var btnPrev: TextView
    private lateinit var btnPlayPause: TextView
    private lateinit var btnStop: TextView
    private lateinit var btnNext: TextView
    private lateinit var btnRepeat: TextView

    private var service: PlaybackService? = null
    private var currentCoverArt: String? = null
    private var shuffling = false
    private var userSeeking = false
    var playbackStarted = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.tv_obsidian_audio_player)

        backdropView = findViewById(R.id.audio_backdrop)
        albumCoverView = findViewById(R.id.audio_album_cover)
        titleView = findViewById(R.id.audio_title)
        artistView = findViewById(R.id.audio_artist)
        formatMetaView = findViewById(R.id.audio_format_meta)
        trackCounterView = findViewById(R.id.audio_track_counter)
        queueCountView = findViewById(R.id.audio_queue_count)
        queueRecycler = findViewById(R.id.audio_queue_list)
        visualizerView = findViewById(R.id.audio_visualizer)
        seekBar = findViewById(R.id.audio_seekbar)
        timeElapsedView = findViewById(R.id.audio_time_elapsed)
        timeTotalView = findViewById(R.id.audio_time_total)

        btnBack = findViewById(R.id.audio_btn_back)
        btnVizTop = findViewById(R.id.audio_btn_viz_top)
        btnShuffle = findViewById(R.id.audio_btn_shuffle)
        btnPrev = findViewById(R.id.audio_btn_prev)
        btnPlayPause = findViewById(R.id.audio_btn_play_pause)
        btnStop = findViewById(R.id.audio_btn_stop)
        btnNext = findViewById(R.id.audio_btn_next)
        btnRepeat = findViewById(R.id.audio_btn_repeat)

        // Restore saved visualizer style
        val savedStyle = Settings.getInstance(this).getString(PREF_VIZ_STYLE, ObsidianVisualizerView.Style.SPECTRUM.name)
        visualizerView.style = try {
            ObsidianVisualizerView.Style.valueOf(savedStyle ?: ObsidianVisualizerView.Style.SPECTRUM.name)
        } catch (_: Throwable) {
            ObsidianVisualizerView.Style.SPECTRUM
        }
        updateVizLabel()
        visualizerView.onBitstreamModeChanged = { bitstream ->
            runOnUiThread {
                albumCoverView.visibility = if (bitstream) View.GONE else View.VISIBLE
                updateVizLabel()
            }
        }

        model = ViewModelProvider(this)[PlaylistModel::class.java]
        queueAdapter = QueueAdapter { index ->
            model.play(index)
        }
        queueRecycler.layoutManager = LinearLayoutManager(this)
        queueRecycler.adapter = queueAdapter

        bindControls()
        observeModel()

        val position = intent.getIntExtra(MEDIA_POSITION, 0)
        if (intent.hasExtra(MEDIA_PLAYLIST)) {
            intent.getLongExtra(MEDIA_PLAYLIST, -1L).let { MediaUtils.openPlaylist(this, it, position) }
        } else {
            intent.parcelableList<MediaWrapper>(MEDIA_LIST)?.let { MediaUtils.openList(this, it, position) }
        }

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                stopAndExit()
            }
        })

        PlaybackService.serviceFlow.onEach { svc ->
            svc?.addCallback(this)
            service = svc
        }.launchIn(MainScope())

        PlaylistManager.showAudioPlayer.observe(this) { showPlayer ->
            if (!showPlayer && playbackStarted) finish()
        }

        btnPlayPause.post { btnPlayPause.requestFocus() }
    }

    private fun bindControls() {
        btnBack.setOnClickListener { stopAndExit() }
        btnStop.setOnClickListener { stopAndExit() }
        btnPlayPause.setOnClickListener { model.togglePlayPause() }
        btnPrev.setOnClickListener { model.previous(false) }
        btnNext.setOnClickListener { model.next() }
        btnVizTop.setOnClickListener { cycleVisualizer() }
        btnShuffle.setOnClickListener { toggleShuffle() }
        btnRepeat.setOnClickListener { cycleRepeat() }

        seekBar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onStartTrackingTouch(sb: SeekBar) {
                userSeeking = true
            }

            override fun onStopTrackingTouch(sb: SeekBar) {
                userSeeking = false
            }

            override fun onProgressChanged(sb: SeekBar, progress: Int, fromUser: Boolean) {
                if (fromUser && model.length > 0) {
                    val targetMs = (progress.toLong() * model.length) / 1000L
                    model.setTime(targetMs)
                    timeElapsedView.text = Tools.millisToString(targetMs)
                }
            }
        })
    }

    private fun observeModel() {
        model.dataset.observe(this) { list ->
            val items = list ?: emptyList()
            queueAdapter.submit(items)
            queueCountView.text = "${items.size} ${if (items.size == 1) "track" else "tracks"}"
            updateCurrentTrackHighlight()
            updateRepeatButton()
        }

        model.playerState.observe(this) { state ->
            updatePlayerState(state)
        }

        model.progress.observe(this) { prog ->
            if (prog == null) return@observe
            val len = prog.length.coerceAtLeast(0L)
            val time = prog.time.coerceAtLeast(0L)
            timeElapsedView.text = Tools.millisToString(time)
            timeTotalView.text = if (len > 0) Tools.millisToString(len) else "--:--"
            if (!userSeeking && len > 0) {
                val pct = ((time * 1000L) / len).toInt().coerceIn(0, 1000)
                seekBar.progress = pct
            }
        }
    }

    private fun updatePlayerState(state: PlayerState?) {
        if (state == null) return
        visualizerView.isPlayingAudio = state.playing
        btnPlayPause.text = if (state.playing) "⏸  Pause" else "▶  Play"

        val mw = model.currentMediaWrapper
        lifecycleScope.launch {
            val decodedUri = mw?.uri?.let { Uri.decode(it.toString()) } ?: ""
            val ext = mw?.uri?.path?.substringAfterLast('.', "")?.uppercase()
                ?.takeIf { it.length in 2..5 } ?: "AUDIO"
            val isAudioTrack = mw == null || mw.type == MediaWrapper.TYPE_AUDIO ||
                ext.lowercase() in setOf("mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "alac", "aiff", "aif", "ape", "dsf", "dff", "wv", "mka", "ac3", "dts", "eac3", "thd", "pcm")
            if (!isAudioTrack && model.switchToVideo()) {
                finish()
                return@launch
            }
            val displayTitle = state.title?.takeIf { it.isNotBlank() }
                ?: mw?.title?.takeIf { it.isNotBlank() }
                ?: "Audio Track"
            val folderName = decodedUri.substringBeforeLast("/", "").substringAfterLast("/", "")
            val displayArtist = state.artist?.takeIf { it.isNotBlank() }
                ?: folderName.takeIf { it.isNotBlank() }
                ?: "Obsidian Audio"

            titleView.text = displayTitle
            artistView.text = displayArtist

            val upperHint = "$displayTitle $folderName $ext".uppercase()
            val codecTag = when {
                upperHint.contains("ATMOS") && upperHint.contains("TRUEHD") -> "DOLBY TRUEHD ATMOS"
                upperHint.contains("TRUEHD") -> "DOLBY TRUEHD"
                upperHint.contains("ATMOS") -> "DOLBY ATMOS"
                upperHint.contains("DTS-HD") || upperHint.contains("DTSHD") -> "DTS-HD MA"
                upperHint.contains("DTS") -> "DTS"
                upperHint.contains("EAC3") || upperHint.contains("DD+") -> "DOLBY DIGITAL+"
                upperHint.contains("AC3") -> "DOLBY DIGITAL"
                else -> ext
            }
            visualizerView.bitstreamLabel = "HDMI BITSTREAM PASSTHROUGH  ·  $codecTag"
            formatMetaView.text = if (visualizerView.isBitstreamActive) {
                "$codecTag  ·  BITSTREAM"
            } else if (state.playing) {
                "$codecTag  ·  PLAYING"
            } else {
                "$codecTag  ·  PAUSED"
            }

            updateCurrentTrackHighlight()

            val artKey = mw?.artworkMrl ?: mw?.uri?.toString()
            if (mw != null && currentCoverArt != artKey) {
                currentCoverArt = artKey
                visualizerView.resetStreamState()
                updateCoverArt(mw.artworkMrl)
            }
        }
    }

    private fun updateCurrentTrackHighlight() {
        val pos = model.currentMediaPosition
        val total = queueAdapter.itemCount.coerceAtLeast(1)
        val shownIdx = if (pos >= 0) pos + 1 else 1
        trackCounterView.text = "Track $shownIdx of $total"
        if (pos >= 0 && pos < queueAdapter.itemCount) {
            queueAdapter.setActiveIndex(pos)
            val lm = queueRecycler.layoutManager as? LinearLayoutManager
            if (lm != null) {
                val first = lm.findFirstCompletelyVisibleItemPosition()
                val last = lm.findLastCompletelyVisibleItemPosition()
                if (pos < first || pos > last) {
                    queueRecycler.smoothScrollToPosition(pos)
                }
            }
        }
    }

    private fun updateCoverArt(artMrl: String?) {
        if (artMrl.isNullOrBlank()) {
            albumCoverView.setImageResource(R.drawable.ic_song_big)
            backdropView.setImageDrawable(null)
            visualizerView.coverBitmap = null
            return
        }
        lifecycleScope.launch {
            val cover = withContext(Dispatchers.IO) {
                try { AudioUtil.readCoverBitmap(Uri.decode(artMrl), 1080) } catch (_: Throwable) { null }
            }
            if (cover == null) {
                albumCoverView.setImageResource(R.drawable.ic_song_big)
                backdropView.setImageDrawable(null)
                visualizerView.coverBitmap = null
            } else {
                albumCoverView.setImageBitmap(cover)
                visualizerView.coverBitmap = cover
                try {
                    UiTools.blurView(backdropView, cover, 15F, Color.argb(140, 7, 10, 16))
                } catch (_: Throwable) {
                    backdropView.setImageBitmap(cover)
                }
            }
        }
    }

    private fun cycleVisualizer() {
        visualizerView.style = visualizerView.style.next()
        Settings.getInstance(this).putSingle(PREF_VIZ_STYLE, visualizerView.style.name)
        updateVizLabel()
    }

    private fun updateVizLabel() {
        if (visualizerView.isBitstreamActive) {
            btnVizTop.text = "✦  Bitstream"
            btnVizTop.setTextColor(Color.parseColor("#38BDF8"))
            return
        }
        val st = visualizerView.style
        btnVizTop.text = if (st == ObsidianVisualizerView.Style.OFF) "✦  Viz: Off" else "✦  ${st.label}"
        btnVizTop.setTextColor(if (st == ObsidianVisualizerView.Style.OFF) Color.parseColor("#94A3B8") else Color.parseColor("#38BDF8"))
    }

    private fun toggleShuffle() {
        shuffling = !shuffling
        val medias = model.medias?.toMutableList() ?: return
        if (shuffling) medias.shuffle() else medias.sortWith(MediaComparators.BY_TRACK_NUMBER)
        model.load(medias, 0)
        btnShuffle.text = if (shuffling) "⇄  Shuffle: On" else "⇄  Shuffle"
        btnShuffle.setTextColor(if (shuffling) Color.parseColor("#38BDF8") else Color.parseColor("#94A3B8"))
    }

    private fun cycleRepeat() {
        model.repeatType = when (model.repeatType) {
            PlaybackStateCompat.REPEAT_MODE_NONE -> PlaybackStateCompat.REPEAT_MODE_ALL
            PlaybackStateCompat.REPEAT_MODE_ALL -> PlaybackStateCompat.REPEAT_MODE_ONE
            else -> PlaybackStateCompat.REPEAT_MODE_NONE
        }
        updateRepeatButton()
    }

    private fun updateRepeatButton() {
        when (model.repeatType) {
            PlaybackStateCompat.REPEAT_MODE_ALL -> {
                btnRepeat.text = "↻  Repeat: All"
                btnRepeat.setTextColor(Color.parseColor("#38BDF8"))
            }
            PlaybackStateCompat.REPEAT_MODE_ONE -> {
                btnRepeat.text = "↻  Repeat: One"
                btnRepeat.setTextColor(Color.parseColor("#38BDF8"))
            }
            else -> {
                btnRepeat.text = "↻  Repeat: Off"
                btnRepeat.setTextColor(Color.parseColor("#94A3B8"))
            }
        }
    }

    private fun stopAndExit() {
        visualizerView.isPlayingAudio = false
        try { model.stop() } catch (_: Throwable) {}
        finish()
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        return when (keyCode) {
            KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE,
            KeyEvent.KEYCODE_MEDIA_PLAY,
            KeyEvent.KEYCODE_MEDIA_PAUSE -> {
                model.togglePlayPause()
                true
            }
            KeyEvent.KEYCODE_MEDIA_STOP -> {
                stopAndExit()
                true
            }
            KeyEvent.KEYCODE_MEDIA_NEXT,
            KeyEvent.KEYCODE_MEDIA_FAST_FORWARD -> {
                model.next()
                true
            }
            KeyEvent.KEYCODE_MEDIA_PREVIOUS,
            KeyEvent.KEYCODE_MEDIA_REWIND -> {
                model.previous(false)
                true
            }
            else -> super.onKeyDown(keyCode, event)
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        visualizerView.isPlayingAudio = false
        service?.removeCallback(this)
    }

    // Kept for PlaylistAdapter compatibility
    fun playSelection() {}
    fun onUpdateFinished() { updateCurrentTrackHighlight() }

    override fun refresh() {}
    override fun update() {}
    override fun onMediaEvent(event: IMedia.Event) {}
    override fun onMediaPlayerEvent(event: MediaPlayer.Event) {
        when (event.type) {
            MediaPlayer.Event.Playing -> {
                playbackStarted = true
                visualizerView.isPlayingAudio = true
            }
            MediaPlayer.Event.Paused,
            MediaPlayer.Event.Stopped -> {
                visualizerView.isPlayingAudio = false
            }
        }
    }

    private class QueueAdapter(
        private val onTrackClick: (Int) -> Unit
    ) : RecyclerView.Adapter<QueueAdapter.VH>() {

        private val items = ArrayList<MediaWrapper>()
        private var activeIndex = -1

        fun submit(list: List<MediaWrapper>) {
            items.clear()
            items.addAll(list)
            notifyDataSetChanged()
        }

        fun setActiveIndex(idx: Int) {
            if (idx == activeIndex) return
            val prev = activeIndex
            activeIndex = idx
            if (prev in items.indices) notifyItemChanged(prev)
            if (idx in items.indices) notifyItemChanged(idx)
        }

        override fun getItemCount(): Int = items.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
            val v = LayoutInflater.from(parent.context)
                .inflate(R.layout.tv_obsidian_queue_item, parent, false)
            return VH(v)
        }

        override fun onBindViewHolder(holder: VH, position: Int) {
            holder.bind(items[position], position, position == activeIndex)
        }

        inner class VH(view: View) : RecyclerView.ViewHolder(view) {
            private val idxView: TextView = view.findViewById(R.id.queue_index)
            private val titleView: TextView = view.findViewById(R.id.queue_title)
            private val artistView: TextView = view.findViewById(R.id.queue_artist)
            private val durView: TextView = view.findViewById(R.id.queue_duration)

            fun bind(mw: MediaWrapper, pos: Int, active: Boolean) {
                itemView.isSelected = active
                idxView.text = if (active) "▶" else "${pos + 1}"
                idxView.setTextColor(if (active) Color.parseColor("#38BDF8") else Color.parseColor("#64748B"))
                titleView.text = mw.title?.takeIf { it.isNotBlank() } ?: mw.fileName ?: "Track ${pos + 1}"
                titleView.setTextColor(if (active) Color.parseColor("#38BDF8") else Color.parseColor("#E2E8F0"))

                val sub = mw.artistName?.takeIf { it.isNotBlank() } ?: mw.albumName?.takeIf { it.isNotBlank() } ?: ""
                if (sub.isNotBlank()) {
                    artistView.text = sub
                    artistView.visibility = View.VISIBLE
                } else {
                    artistView.visibility = View.GONE
                }
                durView.text = if (mw.length > 0) Tools.millisToString(mw.length) else ""
                itemView.setOnClickListener { onTrackClick(pos) }
            }
        }
    }

    companion object {
        const val TAG = "VLC/AudioPlayerActivity"
        const val MEDIA_LIST = "media_list"
        const val MEDIA_PLAYLIST = "media_playlist"
        const val MEDIA_POSITION = "media_position"
        private const val PREF_VIZ_STYLE = "vlc4mvc_audio_viz_style"
    }
}
