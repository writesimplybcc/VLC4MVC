"""
3D-Aware Playback Overlay Window for VLC4MVC-PC (PySide6).

Solves Windows Direct3D HWND airspace by floating a frameless, translucent top-level
overlay window synchronized to the MainWindow geometry and wrapped in StereoViewport
(opaque_bg=False) so every overlay renders stereoscopically in 2D, TAB, SBS, or
HDMI 1.4a 1920x2205 Frame Packing directly on top of live 3D MVC video!

Implements:
1. ▲ Up Timeline HUD:
   - Custom ChapterSeekSlider with crisp vertical chapter notches + floating CH X / N badge
   - Dedicated ■ Stop button alongside Pause, ±10s seek, Prev/Next Chapter, Fullscreen
2. ▼ Down 1/6-Height Horizontal Quick Dock:
   - Audio (N) | Subtitles (N) | Chapters (N) | 3D & Display | ⚙ More | ■ Stop + 3D UI pill
   - Horizontal scrollable card strip occupying ~1/6 of screen height
3. Lower-Middle Quick Settings Popup:
   - Anchored horizontally centered directly ON TOP of the 1/6 horizontal dock when ⚙ More is clicked
"""
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from libvlc_backend import ChapterInfo, OUTPUT_MODES, TrackInfo
from library_manager import format_ms
from stereo_ui import StereoUiController, StereoViewport


class ChapterSeekSlider(QtWidgets.QWidget):
    seekRequested = QtCore.Signal(int)  # target_ms
    hoverChanged = QtCore.Signal(int, int, str)  # (hover_x, hover_ms, chapter_label)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.duration_ms: int = 0
        self.position_ms: int = 0
        self.chapters: List[ChapterInfo] = []
        self._dragging = False
        self._hover_x: int = -1
        self.setFixedHeight(32)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def set_state(self, pos_ms: int, dur_ms: int, chapters: List[ChapterInfo]):
        self.duration_ms = max(0, dur_ms)
        if not self._dragging:
            self.position_ms = max(0, pos_ms)
        self.chapters = chapters
        self.update()

    def _x_to_ms(self, x: float) -> int:
        pad = 12.0
        usable = max(1.0, self.width() - 2 * pad)
        frac = max(0.0, min(1.0, (x - pad) / usable))
        return int(round(frac * self.duration_ms))

    def _ms_to_x(self, ms: int) -> float:
        pad = 12.0
        usable = max(1.0, self.width() - 2 * pad)
        if self.duration_ms <= 0:
            return pad
        frac = max(0.0, min(1.0, ms / float(self.duration_ms)))
        return pad + frac * usable

    def chapter_label_at(self, ms: int) -> str:
        if not self.chapters:
            return format_ms(ms)
        cur = self.chapters[0]
        for ch in self.chapters:
            if ch.time_ms <= ms + 250:
                cur = ch
            else:
                break
        return f"CH {cur.index + 1} / {len(self.chapters)}  ·  {cur.name}"

    def mousePressEvent(self, event: QtGui.QMouseEvent):
        if event.button() == QtCore.Qt.LeftButton and self.duration_ms > 0:
            self._dragging = True
            self.position_ms = self._x_to_ms(event.position().x())
            self.update()
            self.seekRequested.emit(self.position_ms)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent):
        x = int(event.position().x())
        self._hover_x = x
        if self.duration_ms > 0:
            ms = self._x_to_ms(x)
            if self._dragging:
                self.position_ms = ms
                self.seekRequested.emit(ms)
            self.hoverChanged.emit(x, ms, self.chapter_label_at(ms))
        self.update()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent):
        if self._dragging and event.button() == QtCore.Qt.LeftButton:
            self._dragging = False
            self.position_ms = self._x_to_ms(event.position().x())
            self.seekRequested.emit(self.position_ms)
            self.update()

    def leaveEvent(self, event):
        self._hover_x = -1
        self.hoverChanged.emit(-1, self.position_ms, self.chapter_label_at(self.position_ms))
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        cy = h / 2.0
        pad = 12.0
        track_h = 6.0

        # Background rail
        rail = QtCore.QRectF(pad, cy - track_h / 2.0, max(1.0, w - 2 * pad), track_h)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255, 45))
        p.drawRoundedRect(rail, 3.0, 3.0)

        # Played progress fill
        knob_x = self._ms_to_x(self.position_ms)
        if knob_x > pad:
            grad = QtGui.QLinearGradient(pad, cy, knob_x, cy)
            grad.setColorAt(0.0, QtGui.QColor("#0EA5E9"))
            grad.setColorAt(1.0, QtGui.QColor("#7DD3FC"))
            p.setBrush(grad)
            p.drawRoundedRect(QtCore.QRectF(pad, cy - track_h / 2.0, knob_x - pad, track_h), 3.0, 3.0)

        # Chapter notches
        if self.duration_ms > 0 and len(self.chapters) > 1:
            for ch in self.chapters:
                if ch.time_ms <= 0:
                    continue
                nx = self._ms_to_x(ch.time_ms)
                passed = ch.time_ms <= self.position_ms
                notch_color = QtGui.QColor(255, 255, 255, 225) if passed else QtGui.QColor(186, 230, 253, 175)
                p.setPen(QtGui.QPen(notch_color, 1.8))
                p.drawLine(QtCore.QPointF(nx, cy - 8.5), QtCore.QPointF(nx, cy + 8.5))

        # Hover cursor line
        if self._hover_x >= pad and self._hover_x <= w - pad:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 110), 1.0, QtCore.Qt.DashLine))
            p.drawLine(QtCore.QPointF(self._hover_x, 2), QtCore.QPointF(self._hover_x, h - 2))

        # Glowing playhead knob
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(56, 189, 248, 85))
        p.drawEllipse(QtCore.QPointF(knob_x, cy), 11.0, 11.0)
        p.setBrush(QtGui.QColor("#FFFFFF"))
        p.setPen(QtGui.QPen(QtGui.QColor("#38BDF8"), 2.0))
        p.drawEllipse(QtCore.QPointF(knob_x, cy), 6.5, 6.5)

        p.end()


class PlaybackOverlayContent(QtWidgets.QWidget):
    """
    Logical 2D layout of all playback overlays. Wrapped inside StereoViewport(opaque_bg=False)
    so it projects cleanly into 2D, TAB, SBS, or Frame Packing 1920x2205.
    """
    seekRequested = QtCore.Signal(int)
    togglePauseRequested = QtCore.Signal()
    stopRequested = QtCore.Signal()
    prevChapterRequested = QtCore.Signal()
    nextChapterRequested = QtCore.Signal()
    seekDeltaRequested = QtCore.Signal(int)
    fullscreenToggled = QtCore.Signal()
    audioTrackSelected = QtCore.Signal(int)
    spuTrackSelected = QtCore.Signal(int)
    chapterSelected = QtCore.Signal(int)
    outputModeSelected = QtCore.Signal(int)
    swapEyesToggled = QtCore.Signal()
    passthroughToggled = QtCore.Signal()
    audioDelayAdjusted = QtCore.Signal(int)  # delta_ms
    subtitleSizeAdjusted = QtCore.Signal(int)  # delta_pct
    subtitleSizeReset = QtCore.Signal()
    bdPopupMenuRequested = QtCore.Signal()
    closeOverlayRequested = QtCore.Signal()

    def __init__(self, stereo_ctrl: StereoUiController, parent=None):
        super().__init__(parent)
        self.stereo_ctrl = stereo_ctrl
        self.mode: str = "hidden"  # "hidden", "hud", "dock"
        self.dock_tab: str = "audio"  # "audio", "subtitles", "chapters", "display"
        self.more_open: bool = False

        self._audio_tracks: List[TrackInfo] = []
        self._cur_audio_id: int = -1
        self._spu_tracks: List[TrackInfo] = []
        self._cur_spu_id: int = -1
        self._chapters: List[ChapterInfo] = []
        self._cur_chapter_idx: int = -1
        self._output_mode: int = 3
        self._swap_eyes: bool = False
        self._passthrough: bool = True
        self._audio_delay_ms: int = 0
        self._sub_scale: int = 100
        self._is_playing: bool = True
        self._title: str = ""
        self._is_3d_stream: bool = False
        self._bd_menu_mode: bool = False

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self._build_ui()
        self.stereo_ctrl.modeChanged.connect(self._sync_3d_pills)
        self._sync_3d_pills(self.stereo_ctrl.mode)

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── TOP BAR (visible during ▲ Up Timeline HUD) ─────────────────────
        self.top_bar = QtWidgets.QFrame()
        self.top_bar.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(7,10,16,230), stop:1 rgba(7,10,16,0)); border: none; }"
        )
        top_lay = QtWidgets.QHBoxLayout(self.top_bar)
        top_lay.setContentsMargins(32, 18, 32, 22)
        top_lay.setSpacing(12)

        self.lbl_movie_title = QtWidgets.QLabel("Now Playing")
        self.lbl_movie_title.setStyleSheet(
            "color: #FFFFFF; font-family: 'Segoe UI'; font-size: 20px; font-weight: 800; background: transparent;"
        )
        top_lay.addWidget(self.lbl_movie_title)

        self.lbl_stream_badge = QtWidgets.QLabel("MVC 3D")
        self.lbl_stream_badge.setStyleSheet(
            "background-color: rgba(12, 62, 88, 225); color: #7DD3FC; border: 1px solid #38BDF8;"
            " border-radius: 6px; padding: 3px 10px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800;"
        )
        top_lay.addWidget(self.lbl_stream_badge)

        top_lay.addStretch(1)

        self.btn_hud_3d = QtWidgets.QPushButton("3D UI: OFF")
        self.btn_hud_3d.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_hud_3d.setFixedHeight(32)
        self.btn_hud_3d.clicked.connect(lambda: self.stereo_ctrl.toggle_manual())
        top_lay.addWidget(self.btn_hud_3d)

        self.btn_hud_fs = QtWidgets.QPushButton("Fullscreen")
        self.btn_hud_fs.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_hud_fs.setFixedHeight(32)
        self.btn_hud_fs.setStyleSheet(
            "QPushButton { background-color: rgba(18, 26, 40, 215); color: #E2E8F0; border: 1px solid rgba(255,255,255,34);"
            " border-radius: 16px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
        )
        self.btn_hud_fs.clicked.connect(self.fullscreenToggled.emit)
        top_lay.addWidget(self.btn_hud_fs)

        root.addWidget(self.top_bar)
        root.addStretch(1)

        # ── LOWER-MIDDLE QUICK SETTINGS POPUP (directly ON TOP of 1/6 Dock) ──
        popup_row = QtWidgets.QHBoxLayout()
        popup_row.setContentsMargins(24, 0, 24, 14)
        popup_row.addStretch(1)

        self.more_popup = QtWidgets.QFrame()
        self.more_popup.setMaximumWidth(820)
        self.more_popup.setStyleSheet(
            "QFrame { background-color: rgba(11, 16, 25, 242); border: 1.5px solid rgba(125, 211, 252, 110); border-radius: 16px; }"
        )
        pop_lay = QtWidgets.QVBoxLayout(self.more_popup)
        pop_lay.setContentsMargins(20, 14, 20, 14)
        pop_lay.setSpacing(10)

        pop_hdr = QtWidgets.QHBoxLayout()
        lbl_pop = QtWidgets.QLabel("QUICK SETTINGS")
        lbl_pop.setStyleSheet("color: #7DD3FC; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; letter-spacing: 1.5px; border: none; background: transparent;")
        lbl_pop_hint = QtWidgets.QLabel("Lower-middle panel · anchored above Quick Dock")
        lbl_pop_hint.setStyleSheet("color: #64748B; font-family: 'Segoe UI'; font-size: 11px; border: none; background: transparent;")
        btn_pop_close = QtWidgets.QPushButton("✕")
        btn_pop_close.setCursor(QtCore.Qt.PointingHandCursor)
        btn_pop_close.setFixedSize(26, 26)
        btn_pop_close.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,16); color: #CBD5E1; border: none; border-radius: 13px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(255,255,255,34); color: #FFFFFF; }"
        )
        btn_pop_close.clicked.connect(self.toggle_more_popup)
        pop_hdr.addWidget(lbl_pop)
        pop_hdr.addSpacing(10)
        pop_hdr.addWidget(lbl_pop_hint)
        pop_hdr.addStretch(1)
        pop_hdr.addWidget(btn_pop_close)
        pop_lay.addLayout(pop_hdr)

        # Popup Row 1: Subtitles quick chips
        self.pop_sub_row = QtWidgets.QHBoxLayout()
        self.pop_sub_row.setSpacing(8)
        pop_lay.addLayout(self.pop_sub_row)

        # Popup Row 2: 3D Mode quick chips
        self.pop_3d_row = QtWidgets.QHBoxLayout()
        self.pop_3d_row.setSpacing(8)
        pop_lay.addLayout(self.pop_3d_row)

        # Popup Row 3: Playback / Stop / Passthrough / Audio Sync
        self.pop_pb_row = QtWidgets.QHBoxLayout()
        self.pop_pb_row.setSpacing(8)
        pop_lay.addLayout(self.pop_pb_row)

        # Popup Row 3b: Playback -> Subtitles Size (live resize)
        self.pop_subsize_row = QtWidgets.QHBoxLayout()
        self.pop_subsize_row.setSpacing(8)
        pop_lay.addLayout(self.pop_subsize_row)

        popup_row.addWidget(self.more_popup)
        popup_row.addStretch(1)
        root.addLayout(popup_row)

        # ── ▲ UP TIMELINE HUD (Bottom Frosted Band) ─────────────────────────
        self.hud_panel = QtWidgets.QFrame()
        self.hud_panel.setStyleSheet(
            "QFrame { background-color: rgba(10, 15, 24, 232); border-top: 1px solid rgba(125, 211, 252, 65); }"
        )
        hud_lay = QtWidgets.QVBoxLayout(self.hud_panel)
        hud_lay.setContentsMargins(32, 12, 32, 16)
        hud_lay.setSpacing(8)

        # Chapter Callout Pill Row
        ch_pill_row = QtWidgets.QHBoxLayout()
        self.lbl_chapter_pill = QtWidgets.QLabel("CH 1 / 1")
        self.lbl_chapter_pill.setStyleSheet(
            "background-color: rgba(14, 52, 76, 235); color: #E0F2FE; border: 1px solid #38BDF8;"
            " border-radius: 11px; padding: 3px 12px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700;"
        )
        self.lbl_hud_hint = QtWidgets.QLabel("▲ Timeline · ▼ Quick Dock · Space Pause · S Stop · F Fullscreen · ESC Hide")
        self.lbl_hud_hint.setStyleSheet("color: #7C8FA6; font-family: 'Segoe UI'; font-size: 11px; background: transparent; border: none;")
        ch_pill_row.addWidget(self.lbl_chapter_pill)
        ch_pill_row.addStretch(1)
        ch_pill_row.addWidget(self.lbl_hud_hint)
        hud_lay.addLayout(ch_pill_row)

        # Chapter-Notched Seekbar
        self.seek_slider = ChapterSeekSlider()
        self.seek_slider.seekRequested.connect(self.seekRequested.emit)
        self.seek_slider.hoverChanged.connect(self._on_slider_hover)
        hud_lay.addWidget(self.seek_slider)

        # Transport Row
        tr_row = QtWidgets.QHBoxLayout()
        tr_row.setSpacing(10)

        self.lbl_time = QtWidgets.QLabel("00:00  /  00:00")
        self.lbl_time.setStyleSheet("color: #F1F5F9; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; background: transparent; border: none;")
        tr_row.addWidget(self.lbl_time)
        tr_row.addStretch(1)

        def _tbtn(text, cb, style=None):
            b = QtWidgets.QPushButton(text)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setFixedHeight(36)
            b.setStyleSheet(style or (
                "QPushButton { background-color: rgba(24, 34, 50, 225); color: #F1F5F9; border: 1px solid rgba(255,255,255,34);"
                " border-radius: 9px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { background-color: rgba(40, 56, 82, 240); border-color: #7DD3FC; }"
            ))
            b.clicked.connect(cb)
            return b

        self.btn_prev_ch = _tbtn("⏮  Prev Ch", self.prevChapterRequested.emit)
        self.btn_rew = _tbtn("↺  -10s", lambda: self.seekDeltaRequested.emit(-10000))
        self.btn_play_pause = _tbtn(
            "⏸  Pause",
            self.togglePauseRequested.emit,
            "QPushButton { background-color: #FFFFFF; color: #090D16; border: 2px solid #7DD3FC;"
            " border-radius: 9px; padding: 0 20px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 800; }"
            "QPushButton:hover { background-color: #E0F2FE; }",
        )
        self.btn_fwd = _tbtn("↻  +10s", lambda: self.seekDeltaRequested.emit(10000))
        self.btn_next_ch = _tbtn("⏭  Next Ch", self.nextChapterRequested.emit)
        self.btn_hud_stop = _tbtn(
            "■  Stop",
            self.stopRequested.emit,
            "QPushButton { background-color: rgba(153, 27, 27, 225); color: #FEE2E2; border: 1px solid rgba(248, 113, 113, 170);"
            " border-radius: 9px; padding: 0 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
            "QPushButton:hover { background-color: rgba(185, 28, 28, 245); color: #FFFFFF; }",
        )

        for b in (self.btn_prev_ch, self.btn_rew, self.btn_play_pause, self.btn_fwd, self.btn_next_ch, self.btn_hud_stop):
            tr_row.addWidget(b)

        tr_row.addStretch(1)

        self.btn_hud_popup = _tbtn("☰  Pop-Up Menu", self.bdPopupMenuRequested.emit)
        self.btn_hud_popup.hide()
        tr_row.addWidget(self.btn_hud_popup)

        self.btn_open_dock = _tbtn("▼  Quick Dock", lambda: self.set_overlay_mode("dock"))
        tr_row.addWidget(self.btn_open_dock)
        hud_lay.addLayout(tr_row)

        root.addWidget(self.hud_panel)

        # ── ▼ DOWN 1/6-HEIGHT HORIZONTAL QUICK DOCK ─────────────────────────
        self.dock_panel = QtWidgets.QFrame()
        self.dock_panel.setStyleSheet(
            "QFrame { background-color: rgba(9, 13, 21, 242); border-top: 1.5px solid rgba(125, 211, 252, 75); }"
        )
        dock_lay = QtWidgets.QVBoxLayout(self.dock_panel)
        dock_lay.setContentsMargins(24, 10, 24, 10)
        dock_lay.setSpacing(10)

        # Dock Tab Row
        tab_row = QtWidgets.QHBoxLayout()
        tab_row.setSpacing(8)
        self.dock_tab_buttons = {}
        for key, label in (
            ("audio", "Audio"),
            ("subtitles", "Subtitles"),
            ("chapters", "Chapters"),
            ("display", "3D && Display"),
        ):
            b = QtWidgets.QPushButton(label)
            b.setCursor(QtCore.Qt.PointingHandCursor)
            b.setFixedHeight(32)
            b.clicked.connect(lambda _=False, k=key: self.set_dock_tab(k))
            tab_row.addWidget(b)
            self.dock_tab_buttons[key] = b

        self.btn_dock_more = QtWidgets.QPushButton("⚙  More")
        self.btn_dock_more.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_dock_more.setFixedHeight(32)
        self.btn_dock_more.clicked.connect(self.toggle_more_popup)
        tab_row.addWidget(self.btn_dock_more)

        self.btn_dock_popup = QtWidgets.QPushButton("☰  Pop-Up Menu")
        self.btn_dock_popup.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_dock_popup.setFixedHeight(32)
        self.btn_dock_popup.setStyleSheet(
            "QPushButton { background-color: rgba(14, 52, 78, 225); color: #E0F2FE; border: 1px solid #38BDF8;"
            " border-radius: 16px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: rgba(20, 74, 108, 240); color: #FFFFFF; }"
        )
        self.btn_dock_popup.clicked.connect(self.bdPopupMenuRequested.emit)
        self.btn_dock_popup.hide()
        tab_row.addWidget(self.btn_dock_popup)

        self.btn_dock_stop = QtWidgets.QPushButton("■  Stop")
        self.btn_dock_stop.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_dock_stop.setFixedHeight(32)
        self.btn_dock_stop.setStyleSheet(
            "QPushButton { background-color: rgba(153, 27, 27, 225); color: #FEE2E2; border: 1px solid rgba(248, 113, 113, 175);"
            " border-radius: 16px; padding: 0 15px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
            "QPushButton:hover { background-color: rgba(185, 28, 28, 245); color: #FFFFFF; }"
        )
        self.btn_dock_stop.clicked.connect(self.stopRequested.emit)
        tab_row.addWidget(self.btn_dock_stop)

        tab_row.addStretch(1)

        lbl_dock_hint = QtWidgets.QLabel("◀ ▶ Choose  ·  ▲ Timeline  ·  ESC Close")
        lbl_dock_hint.setStyleSheet("color: #64748B; font-family: 'Segoe UI'; font-size: 11px; border: none; background: transparent;")
        tab_row.addWidget(lbl_dock_hint)

        self.btn_dock_3d = QtWidgets.QPushButton("3D UI: OFF")
        self.btn_dock_3d.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_dock_3d.setFixedHeight(32)
        self.btn_dock_3d.clicked.connect(lambda: self.stereo_ctrl.toggle_manual())
        tab_row.addWidget(self.btn_dock_3d)

        dock_lay.addLayout(tab_row)

        # Horizontal Scrollable Cards Strip
        self.dock_scroll = QtWidgets.QScrollArea()
        self.dock_scroll.setWidgetResizable(True)
        self.dock_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.dock_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.dock_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.dock_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:horizontal { height: 5px; background: rgba(255,255,255,10); border-radius: 2px; }"
            "QScrollBar::handle:horizontal { background: rgba(125,211,252,120); border-radius: 2px; min-width: 36px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }"
        )
        self.dock_cards_wrap = QtWidgets.QWidget()
        self.dock_cards_wrap.setStyleSheet("background: transparent;")
        self.dock_cards_lay = QtWidgets.QHBoxLayout(self.dock_cards_wrap)
        self.dock_cards_lay.setContentsMargins(0, 0, 0, 2)
        self.dock_cards_lay.setSpacing(10)
        self.dock_cards_lay.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        self.dock_scroll.setWidget(self.dock_cards_wrap)
        dock_lay.addWidget(self.dock_scroll, 1)

        root.addWidget(self.dock_panel)

        self.set_overlay_mode("hidden")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep the horizontal Quick Dock faithfully at ~1/6 of screen height
        dock_h = max(136, min(200, int(round(self.height() / 6.0))))
        self.dock_panel.setFixedHeight(dock_h)

    def _sync_3d_pills(self, mode: str):
        label = self.stereo_ctrl.badge_label()
        if mode != "OFF":
            st = (
                "QPushButton { background-color: rgba(12, 54, 78, 235); color: #E0F2FE; border: 1.5px solid #38BDF8;"
                " border-radius: 16px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; }"
            )
        else:
            st = (
                "QPushButton { background-color: rgba(20, 29, 44, 220); color: #CBD5E1; border: 1px solid rgba(255,255,255,34);"
                " border-radius: 16px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
            )
        for btn in (self.btn_hud_3d, self.btn_dock_3d):
            btn.setText(label)
            btn.setStyleSheet(st)
        if self.more_open:
            self._rebuild_more_popup()

    def set_overlay_mode(self, mode: str):
        self.mode = mode
        if mode == "hud":
            self.more_open = False
            self.top_bar.show()
            self.hud_panel.show()
            self.dock_panel.hide()
            self.more_popup.hide()
        elif mode == "dock":
            self.top_bar.hide()
            self.hud_panel.hide()
            self.dock_panel.show()
            self.more_popup.setVisible(self.more_open)
            self._style_dock_tabs()
            self._rebuild_dock_cards()
            if self.more_open:
                self._rebuild_more_popup()
        else:
            self.more_open = False
            self.top_bar.hide()
            self.hud_panel.hide()
            self.dock_panel.hide()
            self.more_popup.hide()

    def set_dock_tab(self, tab: str):
        self.dock_tab = tab
        self._style_dock_tabs()
        self._rebuild_dock_cards()

    def toggle_more_popup(self):
        if self.mode != "dock":
            self.mode = "dock"
            self.top_bar.hide()
            self.hud_panel.hide()
            self.dock_panel.show()
            self._rebuild_dock_cards()
        self.more_open = not self.more_open
        self.more_popup.setVisible(self.more_open)
        self._style_dock_tabs()
        if self.more_open:
            self._rebuild_more_popup()

    def _style_dock_tabs(self):
        counts = {
            "audio": f"Audio ({len(self._audio_tracks)})",
            "subtitles": f"Subtitles ({max(0, len(self._spu_tracks) - 1)})",
            "chapters": f"Chapters ({len(self._chapters)})",
            "display": "3D && Display",
        }
        for key, btn in self.dock_tab_buttons.items():
            btn.setText(counts[key])
            if key == self.dock_tab:
                btn.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; color: #090D16; border: none; border-radius: 16px;"
                    " padding: 0 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: rgba(24, 34, 50, 210); color: #CBD5E1; border: 1px solid rgba(255,255,255,24);"
                    " border-radius: 16px; padding: 0 15px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
                    "QPushButton:hover { color: #FFFFFF; border-color: #7DD3FC; }"
                )

        if self.more_open:
            self.btn_dock_more.setStyleSheet(
                "QPushButton { background-color: rgba(14, 62, 92, 240); color: #E0F2FE; border: 1.5px solid #38BDF8;"
                " border-radius: 16px; padding: 0 15px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
            )
        else:
            self.btn_dock_more.setStyleSheet(
                "QPushButton { background-color: rgba(24, 34, 50, 210); color: #CBD5E1; border: 1px solid rgba(255,255,255,24);"
                " border-radius: 16px; padding: 0 15px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { color: #FFFFFF; border-color: #7DD3FC; }"
            )

    def update_playback_state(
        self,
        title: str,
        is_3d_stream: bool,
        is_playing: bool,
        pos_ms: int,
        dur_ms: int,
        audio_tracks: List[TrackInfo],
        cur_audio_id: int,
        spu_tracks: List[TrackInfo],
        cur_spu_id: int,
        chapters: List[ChapterInfo],
        cur_chapter_idx: int,
        output_mode: int,
        swap_eyes: bool,
        passthrough: bool,
        audio_delay_ms: int,
        sub_scale: int = 100,
        bd_menu_mode: bool = False,
    ):
        tracks_changed = (
            len(audio_tracks) != len(self._audio_tracks)
            or cur_audio_id != self._cur_audio_id
            or len(spu_tracks) != len(self._spu_tracks)
            or cur_spu_id != self._cur_spu_id
            or len(chapters) != len(self._chapters)
            or cur_chapter_idx != self._cur_chapter_idx
            or output_mode != self._output_mode
            or swap_eyes != self._swap_eyes
            or passthrough != self._passthrough
            or audio_delay_ms != self._audio_delay_ms
            or sub_scale != self._sub_scale
        )

        self._title = title
        self._is_3d_stream = is_3d_stream
        self._is_playing = is_playing
        self._audio_tracks = audio_tracks
        self._cur_audio_id = cur_audio_id
        self._spu_tracks = spu_tracks
        self._cur_spu_id = cur_spu_id
        self._chapters = chapters
        self._cur_chapter_idx = cur_chapter_idx
        self._output_mode = output_mode
        self._swap_eyes = swap_eyes
        self._passthrough = passthrough
        self._audio_delay_ms = audio_delay_ms
        self._sub_scale = sub_scale
        self._bd_menu_mode = bd_menu_mode

        self.btn_hud_popup.setVisible(bd_menu_mode)
        self.btn_dock_popup.setVisible(bd_menu_mode)
        if bd_menu_mode:
            self.lbl_hud_hint.setText("Disc Menu: Arrows+Enter / Click · P Pop-Up Menu · Tab Timeline · M Quick Dock · S Stop")
        else:
            self.lbl_hud_hint.setText("▲ Timeline · ▼ Quick Dock · Space Pause · S Stop · F Fullscreen · ESC Hide")

        self.lbl_movie_title.setText(title or "Now Playing")
        self.lbl_stream_badge.setText("H.264 MVC 3D" if is_3d_stream else "2D STREAM")
        self.btn_play_pause.setText("⏸  Pause" if is_playing else "▶  Resume")
        self.lbl_time.setText(f"{format_ms(pos_ms)}  /  {format_ms(dur_ms)}")
        self.seek_slider.set_state(pos_ms, dur_ms, chapters)

        if self.seek_slider._hover_x < 0:
            self.lbl_chapter_pill.setText(self.seek_slider.chapter_label_at(pos_ms))

        if tracks_changed and self.mode == "dock":
            self._style_dock_tabs()
            self._rebuild_dock_cards()
            if self.more_open:
                self._rebuild_more_popup()

    def _on_slider_hover(self, x: int, ms: int, label: str):
        if x >= 0:
            self.lbl_chapter_pill.setText(f"{label}  ({format_ms(ms)})")
        else:
            self.lbl_chapter_pill.setText(label)

    def _make_dock_card(self, title: str, subtitle: str, active: bool, callback) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton(f"{'●  ' if active else ''}{title}\n{subtitle}")
        btn.setCursor(QtCore.Qt.PointingHandCursor)
        btn.setFixedSize(215, 74)
        if active:
            btn.setStyleSheet(
                "QPushButton { background-color: rgba(14, 52, 78, 235); color: #FFFFFF; border: 2px solid #7DD3FC;"
                " border-radius: 12px; padding: 8px 12px; text-align: left; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
            )
        else:
            btn.setStyleSheet(
                "QPushButton { background-color: rgba(20, 28, 42, 225); color: #CBD5E1; border: 1px solid rgba(255,255,255,26);"
                " border-radius: 12px; padding: 8px 12px; text-align: left; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
                "QPushButton:hover { background-color: rgba(32, 46, 68, 235); border-color: #7DD3FC; color: #FFFFFF; }"
            )
        btn.clicked.connect(callback)
        return btn

    def _rebuild_dock_cards(self):
        while self.dock_cards_lay.count():
            ch = self.dock_cards_lay.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        active_card = None

        if self.dock_tab == "audio":
            if not self._audio_tracks:
                self.dock_cards_lay.addWidget(self._make_dock_card("No Audio Tracks", "Waiting for stream...", False, lambda: None))
            for t in self._audio_tracks:
                is_act = (t.track_id == self._cur_audio_id)
                sub = "WASAPI Passthrough · Active" if (is_act and self._passthrough) else ("Active Track" if is_act else "Click to switch")
                c = self._make_dock_card(t.name[:28], sub, is_act, lambda _=False, tid=t.track_id: self.audioTrackSelected.emit(tid))
                self.dock_cards_lay.addWidget(c)
                if is_act:
                    active_card = c

        elif self.dock_tab == "subtitles":
            if not self._spu_tracks:
                self.dock_cards_lay.addWidget(self._make_dock_card("Subtitles Off", "No subtitle tracks", True, lambda: None))
            for t in self._spu_tracks:
                is_act = (t.track_id == self._cur_spu_id)
                sub = "Disabled" if t.track_id == -1 else ("Active Subtitles" if is_act else "Click to enable")
                c = self._make_dock_card(t.name[:28], sub, is_act, lambda _=False, tid=t.track_id: self.spuTrackSelected.emit(tid))
                self.dock_cards_lay.addWidget(c)
                if is_act:
                    active_card = c

        elif self.dock_tab == "chapters":
            if not self._chapters:
                self.dock_cards_lay.addWidget(self._make_dock_card("No Chapters", "Single continuous stream", False, lambda: None))
            for ch in self._chapters:
                is_act = (ch.index == self._cur_chapter_idx)
                title = f"CH {ch.index + 1:02d} · {ch.name[:18]}"
                sub = f"Starts at {format_ms(ch.time_ms)}"
                c = self._make_dock_card(title, sub, is_act, lambda _=False, idx=ch.index: self.chapterSelected.emit(idx))
                self.dock_cards_lay.addWidget(c)
                if is_act:
                    active_card = c

        elif self.dock_tab == "display":
            for m_id, name, desc, _ in OUTPUT_MODES:
                is_act = (m_id == self._output_mode)
                c = self._make_dock_card(name, desc, is_act, lambda _=False, mid=m_id: self.outputModeSelected.emit(mid))
                self.dock_cards_lay.addWidget(c)
                if is_act:
                    active_card = c
            swap_c = self._make_dock_card(
                f"Swap Eyes: {'ON' if self._swap_eyes else 'OFF'}",
                "Invert Left / Right views",
                self._swap_eyes,
                self.swapEyesToggled.emit,
            )
            self.dock_cards_lay.addWidget(swap_c)

        if active_card is not None:
            QtCore.QTimer.singleShot(0, lambda c=active_card: self.dock_scroll.ensureWidgetVisible(c, 40, 10))

    def _clear_layout(self, lay: QtWidgets.QLayout):
        while lay.count():
            ch = lay.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

    def _chip(self, text: str, active: bool, cb, danger: bool = False) -> QtWidgets.QPushButton:
        b = QtWidgets.QPushButton(text)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setFixedHeight(32)
        if danger:
            b.setStyleSheet(
                "QPushButton { background-color: rgba(153, 27, 27, 230); color: #FEE2E2; border: 1px solid rgba(248, 113, 113, 180);"
                " border-radius: 8px; padding: 0 14px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background-color: rgba(185, 28, 28, 245); color: #FFFFFF; }"
            )
        elif active:
            b.setStyleSheet(
                "QPushButton { background-color: rgba(14, 62, 92, 235); color: #E0F2FE; border: 1.5px solid #38BDF8;"
                " border-radius: 8px; padding: 0 12px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; }"
            )
        else:
            b.setStyleSheet(
                "QPushButton { background-color: rgba(24, 34, 50, 220); color: #CBD5E1; border: 1px solid rgba(255,255,255,28);"
                " border-radius: 8px; padding: 0 12px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 600; }"
                "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
            )
        b.clicked.connect(cb)
        return b

    def _row_label(self, text: str) -> QtWidgets.QLabel:
        l = QtWidgets.QLabel(text)
        l.setFixedWidth(74)
        l.setStyleSheet("color: #94A3B8; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700; border: none; background: transparent;")
        return l

    def _rebuild_more_popup(self):
        for lay in (self.pop_sub_row, self.pop_3d_row, self.pop_pb_row, self.pop_subsize_row):
            self._clear_layout(lay)

        # Row 1: Subtitles
        self.pop_sub_row.addWidget(self._row_label("Subtitles"))
        if self._spu_tracks:
            for t in self._spu_tracks[:5]:
                is_act = (t.track_id == self._cur_spu_id)
                lbl = f"● {t.name[:18]}" if is_act else t.name[:18]
                self.pop_sub_row.addWidget(self._chip(lbl, is_act, lambda _=False, tid=t.track_id: self.spuTrackSelected.emit(tid)))
        else:
            self.pop_sub_row.addWidget(self._chip("Off", True, lambda: None))
        self.pop_sub_row.addStretch(1)

        # Row 2: 3D Mode
        self.pop_3d_row.addWidget(self._row_label("3D Mode"))
        self.pop_3d_row.addWidget(
            self._chip(self.stereo_ctrl.badge_label(), self.stereo_ctrl.mode != "OFF", lambda: self.stereo_ctrl.toggle_manual())
        )
        for m_id, short_lbl in ((3, "TAB (4K)"), (2, "SBS (4K)"), (8, "FP (1920×2205)"), (6, "2D Only")):
            self.pop_3d_row.addWidget(
                self._chip(short_lbl, self._output_mode == m_id, lambda _=False, mid=m_id: self.outputModeSelected.emit(mid))
            )
        self.pop_3d_row.addWidget(
            self._chip(f"Swap Eyes: {'ON' if self._swap_eyes else 'OFF'}", self._swap_eyes, self.swapEyesToggled.emit)
        )
        self.pop_3d_row.addStretch(1)

        # Row 3: Playback & Audio
        self.pop_pb_row.addWidget(self._row_label("Playback"))
        self.pop_pb_row.addWidget(self._chip("■  Stop && Exit", False, self.stopRequested.emit, danger=True))
        self.pop_pb_row.addWidget(
            self._chip(f"Passthrough: {'ON' if self._passthrough else 'OFF'}", self._passthrough, self.passthroughToggled.emit)
        )
        self.pop_pb_row.addWidget(self._chip("Sync -50ms", False, lambda: self.audioDelayAdjusted.emit(-50)))
        self.pop_pb_row.addWidget(
            self._chip(f"Audio Delay: {self._audio_delay_ms:+d} ms", self._audio_delay_ms != 0, lambda: self.audioDelayAdjusted.emit(-self._audio_delay_ms))
        )
        self.pop_pb_row.addWidget(self._chip("Sync +50ms", False, lambda: self.audioDelayAdjusted.emit(50)))
        self.pop_pb_row.addStretch(1)

        # Row 3b: Playback -> Subtitles Size (live resize for SUP/PGS & text subtitles)
        self.pop_subsize_row.addWidget(self._row_label(""))
        lbl_ss = QtWidgets.QLabel("Subtitles Size")
        lbl_ss.setStyleSheet("color: #CBD5E1; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700; border: none; background: transparent;")
        self.pop_subsize_row.addWidget(lbl_ss)
        self.pop_subsize_row.addWidget(self._chip("−10%", False, lambda: self.subtitleSizeAdjusted.emit(-10)))
        self.pop_subsize_row.addWidget(
            self._chip(f"{self._sub_scale}%", self._sub_scale != 100, self.subtitleSizeReset.emit)
        )
        self.pop_subsize_row.addWidget(self._chip("+10%", False, lambda: self.subtitleSizeAdjusted.emit(10)))
        self.pop_subsize_row.addStretch(1)


class PlaybackOverlayWindow(QtWidgets.QWidget):
    """
    Frameless translucent top-level overlay window kept locked to MainWindow's geometry.
    Wraps PlaybackOverlayContent inside StereoViewport(opaque_bg=False).
    """
    keyForwarded = QtCore.Signal(object)

    def __init__(self, stereo_ctrl: StereoUiController, owner: QtWidgets.QWidget):
        super().__init__(owner, QtCore.Qt.FramelessWindowHint | QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, False)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.viewport = StereoViewport(stereo_ctrl, opaque_bg=False, parent=self)
        self.content = PlaybackOverlayContent(stereo_ctrl, parent=self.viewport)
        self.viewport.set_content_widget(self.content)
        lay.addWidget(self.viewport)

    def sync_to_owner(self, owner: QtWidgets.QWidget):
        top_left = owner.mapToGlobal(QtCore.QPoint(0, 0))
        self.setGeometry(QtCore.QRect(top_left, owner.size()))

    def keyPressEvent(self, event: QtGui.QKeyEvent):
        self.keyForwarded.emit(event)
