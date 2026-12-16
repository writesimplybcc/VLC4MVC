"""
VLC4MVC-PC — Native Windows 3D MVC Cinema Player (PySide6 + LibVLC 3.0.x + edge264-mvc).

Features:
- Obsidian Cinema Wall Home UI (6-cards-across responsive shelf, Hero Spotlight with
  Play in 3D + Play in 2D + Resume, floating top pill nav, one-click 3D UI toggle)
- Full-App Stereoscopic 3D Interface (TAB, SBS, and HDMI 1.4a 1920x2205 Frame Packing)
  with Auto-Detect 3D UI State Machine (starts 2D, auto-activates 3D on MVC playback,
  stays sticky on menu return, reverts to 2D on 2D stream playback)
- Playback ▲ Up Chapter-Notched Timeline HUD + dedicated ■ Stop button
- Playback ▼ Down 1/6-Height Horizontal Quick Dock + Lower-Middle Quick Settings Popup
- Direct CLI / Emby External Player / Drag-and-Drop playback support
"""
import os
import sys
import time
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

# Ensure sibling modules resolve cleanly when launched from anywhere
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
APP_ROOT = os.path.dirname(SRC_DIR)
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from audio_player_ui import ObsidianAudioPlayerWidget
from libvlc_backend import (
    LibVlcBackend,
    get_native_mvc_active,
    get_native_mvc_mode,
    output_mode_to_stereo,
)
from library_manager import (
    AppConfig,
    MEDIA_EXTS,
    VIDEO_EXTS,
    is_audio_file,
    is_likely_3d_name,
    list_folder_audio,
)
from obsidian_home import ObsidianHomeWidget
from playback_overlay import PlaybackOverlayWindow
from stereo_ui import StereoUiController, StereoViewport


class VideoSurfaceWidget(QtWidgets.QWidget):
    mouseMoved = QtCore.Signal()
    clicked = QtCore.Signal()
    doubleClicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_NativeWindow, True)
        self.setAttribute(QtCore.Qt.WA_DontCreateNativeAncestors, True)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setStyleSheet("background-color: #000000;")

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtCore.Qt.black)
        p.end()

    def mouseMoveEvent(self, event):
        self.mouseMoved.emit()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)


class VLC4MVCMainWindow(QtWidgets.QMainWindow):
    def __init__(self, initial_file: Optional[str] = None):
        super().__init__()
        self.setWindowTitle("VLC4MVC Cinema · Windows 3D MVC Player")
        self.resize(1366, 768)
        self.setMinimumSize(960, 540)
        self.setAcceptDrops(True)
        self.setStyleSheet("QMainWindow { background-color: #070A10; }")

        self.config = AppConfig()
        self.stereo_ctrl = StereoUiController(self.config)

        plugin_root = os.path.join(APP_ROOT, "plugins")
        self.backend = LibVlcBackend(
            plugin_root=plugin_root,
            passthrough=self.config.passthrough,
            sub_scale=self.config.sub_scale,
        )

        self._in_playback = False
        self._in_audio_playback = False
        self._audio_playlist: list[str] = []
        self._audio_index: int = 0
        self._current_path: str = ""
        self._current_title: str = ""
        self._current_use_mvc: bool = False
        self._current_bd_menu: bool = False
        self._playback_started_ts: float = 0.0
        self._stream_mode_resolved: bool = False
        self._was_fullscreen_before_play: bool = False

        # Central Stack: Home (StereoViewport) vs Video HWND vs Audio Player (StereoViewport)
        self.stack = QtWidgets.QStackedWidget(self)
        self.setCentralWidget(self.stack)

        self.home_viewport = StereoViewport(self.stereo_ctrl, opaque_bg=True, parent=self.stack)
        self.home_widget = ObsidianHomeWidget(self.config, self.stereo_ctrl, parent=self.home_viewport)
        self.home_viewport.set_content_widget(self.home_widget)
        self.stack.addWidget(self.home_viewport)

        self.video_surface = VideoSurfaceWidget(self.stack)
        self.stack.addWidget(self.video_surface)

        self.audio_viewport = StereoViewport(self.stereo_ctrl, opaque_bg=True, parent=self.stack)
        self.audio_widget = ObsidianAudioPlayerWidget(parent=self.audio_viewport)
        self.audio_viewport.set_content_widget(self.audio_widget)
        self.stack.addWidget(self.audio_viewport)

        # Frameless Translucent Top-Level Playback Overlay (bypasses Direct3D HWND airspace)
        self.overlay = PlaybackOverlayWindow(self.stereo_ctrl, owner=self)
        self.overlay.hide()

        self._connect_signals()

        # Timers
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(350)
        self._poll_timer.timeout.connect(self._poll_playback)

        self._viz_timer = QtCore.QTimer(self)
        self._viz_timer.setInterval(16)  # ~60 fps live FFT audio visualizer
        self._viz_timer.timeout.connect(self._tick_audio_viz)

        self._hud_hide_timer = QtCore.QTimer(self)
        self._hud_hide_timer.setSingleShot(True)
        self._hud_hide_timer.setInterval(5500)
        self._hud_hide_timer.timeout.connect(self._auto_hide_hud)

        if initial_file and os.path.isfile(initial_file):
            use_menu = bool(initial_file.lower().endswith(".iso") and self.config.bd_iso_menu)
            QtCore.QTimer.singleShot(
                120,
                lambda f=initial_file, m=use_menu: self.start_playback(f, play_in_3d=True, start_ms=0, bd_menu=m),
            )

    def _connect_signals(self):
        # Home signals
        self.home_widget.playRequested.connect(self.start_playback)
        self.home_widget.openFileRequested.connect(self.open_file_dialog)
        self.home_widget.passthroughChanged.connect(self._on_passthrough_changed_from_settings)
        self.home_widget.subScaleChanged.connect(self._on_sub_scale_changed_from_settings)

        # Video surface mouse signals
        self.video_surface.mouseMoved.connect(self._on_video_mouse_move)
        self.video_surface.clicked.connect(self._on_video_click)
        self.video_surface.doubleClicked.connect(self.toggle_fullscreen)

        # Overlay signals
        c = self.overlay.content
        c.seekRequested.connect(self._on_seek)
        c.togglePauseRequested.connect(self._on_toggle_pause)
        c.stopRequested.connect(self.stop_playback)
        c.prevChapterRequested.connect(self._on_prev_chapter)
        c.nextChapterRequested.connect(self._on_next_chapter)
        c.seekDeltaRequested.connect(self._on_seek_delta)
        c.fullscreenToggled.connect(self.toggle_fullscreen)
        c.audioTrackSelected.connect(self._on_select_audio)
        c.spuTrackSelected.connect(self._on_select_spu)
        c.chapterSelected.connect(self._on_select_chapter)
        c.outputModeSelected.connect(self._on_change_output_mode_live)
        c.swapEyesToggled.connect(self._on_toggle_swap_live)
        c.passthroughToggled.connect(self._on_toggle_passthrough_live)
        c.audioDelayAdjusted.connect(self._on_adjust_audio_delay)
        c.subtitleSizeAdjusted.connect(self._on_adjust_subtitle_size)
        c.subtitleSizeReset.connect(self._on_reset_subtitle_size)
        c.bdPopupMenuRequested.connect(self._on_bd_popup_menu)
        c.closeOverlayRequested.connect(self.hide_overlay)
        self.overlay.keyForwarded.connect(self.keyPressEvent)

        # Obsidian Audio Player signals
        self.audio_widget.prevRequested.connect(self._on_audio_prev)
        self.audio_widget.togglePauseRequested.connect(self._on_toggle_pause)
        self.audio_widget.stopRequested.connect(self.stop_playback)
        self.audio_widget.nextRequested.connect(self._on_audio_next)
        self.audio_widget.seekRequested.connect(self._on_seek)
        self.audio_widget.trackIndexRequested.connect(self._on_audio_select_index)

    # ── FILE OPEN & DRAG-DROP ───────────────────────────────────────────────

    def open_file_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Open 3D MVC, 2D Movie, or Audio File",
            self.config.library_folders[0] if self.config.library_folders else "",
            "Media Files (*.mkv *.mp4 *.m2ts *.ts *.mov *.avi *.iso *.webm *.flac *.mp3 *.wav *.m4a *.aac *.ogg *.opus *.wma *.alac *.aiff);;All Files (*.*)",
        )
        if path and os.path.isfile(path):
            use_menu = bool(path.lower().endswith(".iso") and self.config.bd_iso_menu)
            self.start_playback(path, play_in_3d=True, start_ms=0 if use_menu else self.config.get_resume(path), bd_menu=use_menu)

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                ext = os.path.splitext(url.toLocalFile())[1].lower()
                if ext in MEDIA_EXTS:
                    event.acceptProposedAction()
                    return

    def dropEvent(self, event: QtGui.QDropEvent):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if os.path.isfile(path):
                use_menu = bool(path.lower().endswith(".iso") and self.config.bd_iso_menu)
                self.start_playback(path, play_in_3d=True, start_ms=0 if use_menu else self.config.get_resume(path), bd_menu=use_menu)
                return

    # ── PLAYBACK LIFECYCLE ──────────────────────────────────────────────────

    def start_audio_playback(self, path: str, playlist: Optional[list[str]] = None, index: Optional[int] = None):
        if not os.path.isfile(path):
            return
        if playlist is None:
            playlist = list_folder_audio(path)
        if not playlist:
            playlist = [path]
        if index is None:
            norm_p = os.path.normcase(os.path.abspath(path))
            index = 0
            for i, p in enumerate(playlist):
                if os.path.normcase(os.path.abspath(p)) == norm_p:
                    index = i
                    break

        self._audio_playlist = playlist
        self._audio_index = max(0, min(len(playlist) - 1, index))
        cur_path = self._audio_playlist[self._audio_index]
        self._current_path = cur_path
        self._current_title = os.path.splitext(os.path.basename(cur_path))[0]
        self._current_use_mvc = False
        self._current_bd_menu = False
        self._in_playback = True
        self._in_audio_playback = True
        self._playback_started_ts = time.monotonic()

        self.hide_overlay()
        self.audio_widget.set_playlist(self._audio_playlist, self._audio_index)
        self.stack.setCurrentWidget(self.audio_viewport)
        self.backend.play(
            path=cur_path,
            use_mvc=False,
            output_mode=6,
            swap_eyes=False,
            start_ms=0,
            bd_menu=False,
            audio_viz=True,
        )
        self._poll_timer.start()
        self._viz_timer.start()

    def _on_audio_prev(self):
        if not self._in_audio_playback or not self._audio_playlist:
            return
        if self.backend.get_time_ms() > 3500:
            self.backend.seek_ms(0)
            return
        new_idx = (self._audio_index - 1) % len(self._audio_playlist)
        self.start_audio_playback(self._audio_playlist[new_idx], self._audio_playlist, new_idx)

    def _on_audio_next(self):
        if not self._in_audio_playback or not self._audio_playlist:
            return
        new_idx = (self._audio_index + 1) % len(self._audio_playlist)
        self.start_audio_playback(self._audio_playlist[new_idx], self._audio_playlist, new_idx)

    def _on_audio_select_index(self, idx: int):
        if not self._in_audio_playback or not (0 <= idx < len(self._audio_playlist)):
            return
        self.start_audio_playback(self._audio_playlist[idx], self._audio_playlist, idx)

    def _tick_audio_viz(self):
        if not self._in_audio_playback:
            self._viz_timer.stop()
            return
        snap = self.backend.get_viz_snapshot()
        self.audio_widget.update_playback_state(
            pos_ms=self.backend.get_time_ms(),
            dur_ms=self.backend.get_length_ms(),
            playing=self.backend.is_playing(),
            snap=snap,
        )

    def start_playback(self, path: str, play_in_3d: bool, start_ms: int = 0, bd_menu: bool = False):
        if not os.path.isfile(path):
            return
        if is_audio_file(path):
            self.start_audio_playback(path)
            return

        self._in_audio_playback = False
        self._viz_timer.stop()
        self._current_path = path
        item = self.config.build_media_item(path)
        self._current_title = item.title
        # Note: vlc4mvc_win.c automatically stays in 2D for non-MVC H.264 / 2D ISOs
        # and only engages 3D TAB/SBS/FP when real MVC right-eye frames exist.
        self._current_use_mvc = bool(play_in_3d and self.config.output_mode != 6)
        self._current_bd_menu = bool(bd_menu and path.lower().endswith(".iso"))
        self._playback_started_ts = time.monotonic()
        self._stream_mode_resolved = False

        # Honor explicit "Play in 2D" without overriding the user's main-page 3D UI toggle
        self.stereo_ctrl.force_2d_next = not self._current_use_mvc

        self._in_playback = True
        self.stack.setCurrentWidget(self.video_surface)
        self._was_fullscreen_before_play = self.isFullScreen()
        if self.config.data.get("fullscreen_on_play", True) and not self.isFullScreen():
            self.showFullScreen()

        # Bind native HWND before play()
        hwnd = int(self.video_surface.winId())
        self.backend.set_hwnd(hwnd)
        self.backend.play(
            path=path,
            use_mvc=self._current_use_mvc,
            output_mode=self.config.output_mode,
            swap_eyes=self.config.swap_eyes,
            start_ms=start_ms,
            bd_menu=self._current_bd_menu,
        )

        self._poll_timer.start()
        if not self._current_bd_menu:
            self.show_overlay("hud", auto_hide=True)
        else:
            self.hide_overlay()

    def stop_playback(self):
        if not self._in_playback:
            return
        pos_ms = self.backend.get_time_ms()
        dur_ms = self.backend.get_length_ms()
        if self._current_path:
            self.config.record_playback(self._current_path, pos_ms, dur_ms)

        self._poll_timer.stop()
        self._viz_timer.stop()
        self._hud_hide_timer.stop()
        self.hide_overlay()
        self.backend.stop()
        self._in_playback = False
        self._in_audio_playback = False

        # Note: Do NOT reset StereoUiController here! 3D UI stays sticky on Home return
        # so the user's projector remains locked in 3D until a 2D movie plays or toggled OFF.
        self.stereo_ctrl.force_2d_next = False

        if not self._was_fullscreen_before_play and self.isFullScreen():
            self.showNormal()

        self.stack.setCurrentWidget(self.home_viewport)
        self.home_widget.refresh_library(history_only=(self.home_widget.active_tab == "history"))
        self.home_widget.setFocus()

    def _restart_current_live(self):
        if not self._in_playback or not self._current_path:
            return
        pos_ms = self.backend.get_time_ms()
        use_mvc = (self.config.output_mode != 6)
        self._current_use_mvc = use_mvc
        self._playback_started_ts = time.monotonic()
        self._stream_mode_resolved = False
        self.stereo_ctrl.force_2d_next = not use_mvc
        if not use_mvc:
            self.stereo_ctrl.on_stream_detected(False)

        self.backend.stop()
        self.backend.set_hwnd(int(self.video_surface.winId()))
        self.backend.play(
            path=self._current_path,
            use_mvc=use_mvc,
            output_mode=self.config.output_mode,
            swap_eyes=self.config.swap_eyes,
            start_ms=pos_ms,
            bd_menu=self._current_bd_menu,
        )

    # ── LIVE POLLING & AUTO-DETECT 3D UI STATE MACHINE ──────────────────────

    def _poll_playback(self):
        if not self._in_playback:
            return

        state = self.backend.get_state()
        # libvlc_Ended == 6, libvlc_Error == 7
        if state in (6, 7) and (time.monotonic() - self._playback_started_ts) > 1.5:
            if self._in_audio_playback and state == 6 and self._audio_index + 1 < len(self._audio_playlist):
                self._on_audio_next()
                return
            self.stop_playback()
            return

        if self._in_audio_playback:
            return

        pos_ms = self.backend.get_time_ms()
        dur_ms = self.backend.get_length_ms()
        playing = self.backend.is_playing()
        elapsed = time.monotonic() - self._playback_started_ts

        # Auto-Detect 3D UI State Machine:
        # Check live native plugin env var VLC4MVC_ACTIVE ("1" when MVC 3D stream is decoding)
        mvc_active = get_native_mvc_active()
        native_mode = get_native_mvc_mode()
        if mvc_active and not self._stream_mode_resolved:
            self._stream_mode_resolved = True
            self.stereo_ctrl.on_stream_detected(True, native_mode)
        elif (not mvc_active) and (not self._stream_mode_resolved) and (elapsed > 2.2) and (state == 3 or pos_ms > 200):
            # Confirmed 2D playback (non-MVC file or Play in 2D) -> auto-revert UI to 2D
            self._stream_mode_resolved = True
            self.stereo_ctrl.on_stream_detected(False)

        if self.overlay.isVisible():
            cur_a, a_tracks = self.backend.get_audio_tracks()
            cur_s, s_tracks = self.backend.get_spu_tracks()
            cur_c, chapters = self.backend.get_chapters()
            delay_ms = int(round(self.backend.get_audio_delay_us() / 1000.0))

            self.overlay.content.update_playback_state(
                title=self._current_title,
                is_3d_stream=mvc_active,
                is_playing=playing,
                pos_ms=pos_ms,
                dur_ms=dur_ms,
                audio_tracks=a_tracks,
                cur_audio_id=cur_a,
                spu_tracks=s_tracks,
                cur_spu_id=cur_s,
                chapters=chapters,
                cur_chapter_idx=cur_c,
                output_mode=self.config.output_mode,
                swap_eyes=self.config.swap_eyes,
                passthrough=self.config.passthrough,
                audio_delay_ms=delay_ms,
                sub_scale=self.config.sub_scale,
                bd_menu_mode=self._current_bd_menu,
            )

    # ── OVERLAY CONTROL & GEOMETRY SYNC ─────────────────────────────────────

    def show_overlay(self, mode: str, auto_hide: bool = False):
        if not self._in_playback:
            return
        self.overlay.sync_to_owner(self)
        self.overlay.content.set_overlay_mode(mode)
        self.overlay.show()
        self.overlay.raise_()
        self._poll_playback()
        if auto_hide and mode == "hud":
            self._hud_hide_timer.start()
        else:
            self._hud_hide_timer.stop()

    def hide_overlay(self):
        self._hud_hide_timer.stop()
        self.overlay.content.set_overlay_mode("hidden")
        self.overlay.hide()
        self.activateWindow()
        self.setFocus()

    def _auto_hide_hud(self):
        if self._in_playback and self.overlay.content.mode == "hud" and self.backend.is_playing():
            self.hide_overlay()

    def _on_video_mouse_move(self):
        if self._in_playback and not self._current_bd_menu and self.overlay.content.mode != "dock":
            self.show_overlay("hud", auto_hide=True)

    def _on_video_click(self):
        if not self._in_playback or self._current_bd_menu:
            return
        if self.overlay.isVisible():
            self.hide_overlay()
        else:
            self.show_overlay("hud", auto_hide=True)

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.overlay.isVisible():
            self.overlay.sync_to_owner(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.overlay.isVisible():
            self.overlay.sync_to_owner(self)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.WindowStateChange and self.overlay.isVisible():
            QtCore.QTimer.singleShot(30, lambda: self.overlay.sync_to_owner(self))

    # ── PLAYBACK ACTIONS ────────────────────────────────────────────────────

    def _on_seek(self, target_ms: int):
        self.backend.seek_ms(target_ms)
        if self.overlay.content.mode == "hud":
            self._hud_hide_timer.start()

    def _on_seek_delta(self, delta_ms: int):
        self.backend.seek_delta_ms(delta_ms)
        self.show_overlay("hud", auto_hide=True)

    def _on_toggle_pause(self):
        self.backend.toggle_pause()
        QtCore.QTimer.singleShot(80, self._poll_playback)
        if self.overlay.content.mode == "hud":
            self._hud_hide_timer.start()

    def _on_prev_chapter(self):
        self.backend.prev_chapter()
        self.show_overlay("hud", auto_hide=True)

    def _on_next_chapter(self):
        self.backend.next_chapter()
        self.show_overlay("hud", auto_hide=True)

    def _on_select_audio(self, tid: int):
        self.backend.set_audio_track(tid)
        QtCore.QTimer.singleShot(100, self._poll_playback)

    def _on_select_spu(self, tid: int):
        self.backend.set_spu_track(tid)
        QtCore.QTimer.singleShot(100, self._poll_playback)

    def _on_select_chapter(self, idx: int):
        self.backend.set_chapter(idx)
        QtCore.QTimer.singleShot(100, self._poll_playback)

    def _on_change_output_mode_live(self, mode_id: int):
        self.stereo_ctrl.update_preferred_output_mode(mode_id)
        self._restart_current_live()

    def _on_toggle_swap_live(self):
        self.config.swap_eyes = not self.config.swap_eyes
        self._restart_current_live()

    def _on_toggle_passthrough_live(self):
        new_val = not self.config.passthrough
        self.config.passthrough = new_val
        pos_ms = self.backend.get_time_ms()
        self.backend.set_passthrough(new_val)
        if self._in_playback:
            self.backend.set_hwnd(int(self.video_surface.winId()))
            self.backend.play(
                path=self._current_path,
                use_mvc=self._current_use_mvc,
                output_mode=self.config.output_mode,
                swap_eyes=self.config.swap_eyes,
                start_ms=pos_ms,
                bd_menu=self._current_bd_menu,
            )

    def _on_passthrough_changed_from_settings(self, enabled: bool):
        if not self._in_playback:
            self.backend.set_passthrough(enabled)

    def _on_adjust_audio_delay(self, delta_ms: int):
        cur_us = self.backend.get_audio_delay_us()
        self.backend.set_audio_delay_us(cur_us + delta_ms * 1000)
        QtCore.QTimer.singleShot(60, self._poll_playback)

    def _on_adjust_subtitle_size(self, delta_pct: int):
        next_scale = max(50, min(200, self.config.sub_scale + delta_pct))
        self.config.sub_scale = next_scale
        self.backend.set_sub_scale(next_scale)
        self._poll_playback()

    def _on_reset_subtitle_size(self):
        self.config.sub_scale = 100
        self.backend.set_sub_scale(100)
        self._poll_playback()

    def _on_sub_scale_changed_from_settings(self, scale_pct: int):
        self.backend.set_sub_scale(scale_pct)

    def _on_bd_popup_menu(self):
        if self._in_playback and self._current_bd_menu:
            self.hide_overlay()
            self.backend.navigate(5)  # libvlc_navigate_popup

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        if self.overlay.isVisible():
            QtCore.QTimer.singleShot(40, lambda: self.overlay.sync_to_owner(self))

    # ── KEYBOARD / REMOTE MAPPING ───────────────────────────────────────────

    def keyPressEvent(self, event: QtGui.QKeyEvent):
        k = event.key()

        if k in (QtCore.Qt.Key_F, QtCore.Qt.Key_F11):
            self.toggle_fullscreen()
            return

        if k == QtCore.Qt.Key_3:
            self.stereo_ctrl.toggle_manual()
            return

        if not self._in_playback:
            if k == QtCore.Qt.Key_Escape and self.isFullScreen():
                self.showNormal()
                return
            self.home_widget.keyPressEvent(event)
            return

        if self._in_audio_playback:
            if k == QtCore.Qt.Key_Space:
                self._on_toggle_pause()
                return
            if k in (QtCore.Qt.Key_S, QtCore.Qt.Key_MediaStop, QtCore.Qt.Key_Escape):
                self.stop_playback()
                return
            if k in (QtCore.Qt.Key_P, QtCore.Qt.Key_PageUp, QtCore.Qt.Key_MediaPrevious):
                self._on_audio_prev()
                return
            if k in (QtCore.Qt.Key_N, QtCore.Qt.Key_PageDown, QtCore.Qt.Key_MediaNext):
                self._on_audio_next()
                return
            if k == QtCore.Qt.Key_Left:
                self._on_seek_delta(-10000)
                return
            if k == QtCore.Qt.Key_Right:
                self._on_seek_delta(10000)
                return
            if k == QtCore.Qt.Key_V:
                self.audio_widget.cycle_visualizer()
                return
            super().keyPressEvent(event)
            return

        # Full Disc Menu (BD-J / HDMV) interactive navigation when overlay is hidden
        if self._current_bd_menu:
            if k == QtCore.Qt.Key_P:
                self._on_bd_popup_menu()
                return
            if k == QtCore.Qt.Key_Tab:
                if self.overlay.isVisible() and self.overlay.content.mode == "hud":
                    self.hide_overlay()
                else:
                    self.show_overlay("hud", auto_hide=True)
                return
            if not self.overlay.isVisible():
                nav_map = {
                    QtCore.Qt.Key_Return: 0,
                    QtCore.Qt.Key_Enter: 0,
                    QtCore.Qt.Key_Up: 1,
                    QtCore.Qt.Key_Down: 2,
                    QtCore.Qt.Key_Left: 3,
                    QtCore.Qt.Key_Right: 4,
                }
                if k in nav_map:
                    self.backend.navigate(nav_map[k])
                    return

        # Active Playback Shortcuts (matches VLC4MVC Android TV D-Pad mapping)
        if k == QtCore.Qt.Key_Up:
            if self.overlay.isVisible() and self.overlay.content.mode == "hud":
                self.hide_overlay()
            else:
                self.show_overlay("hud", auto_hide=True)
            return

        if k == QtCore.Qt.Key_Down:
            if self.overlay.isVisible() and self.overlay.content.mode == "dock":
                self.hide_overlay()
            else:
                self.show_overlay("dock", auto_hide=False)
            return

        if k == QtCore.Qt.Key_M:
            if not self.overlay.isVisible() or self.overlay.content.mode != "dock":
                self.show_overlay("dock", auto_hide=False)
            self.overlay.content.toggle_more_popup()
            return

        if k == QtCore.Qt.Key_Space:
            self._on_toggle_pause()
            if not self.overlay.isVisible():
                self.show_overlay("hud", auto_hide=True)
            return

        if k in (QtCore.Qt.Key_S, QtCore.Qt.Key_MediaStop):
            self.stop_playback()
            return

        if k == QtCore.Qt.Key_Left:
            self._on_seek_delta(-10000)
            return

        if k == QtCore.Qt.Key_Right:
            self._on_seek_delta(10000)
            return

        if k == QtCore.Qt.Key_PageUp:
            self._on_prev_chapter()
            return

        if k == QtCore.Qt.Key_PageDown:
            self._on_next_chapter()
            return

        if k == QtCore.Qt.Key_Escape:
            if self.overlay.isVisible():
                if self.overlay.content.more_open:
                    self.overlay.content.toggle_more_popup()
                else:
                    self.hide_overlay()
            elif self.isFullScreen():
                self.showNormal()
            else:
                self.stop_playback()
            return

        super().keyPressEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent):
        if self._in_playback and self._current_path:
            self.config.record_playback(
                self._current_path,
                self.backend.get_time_ms(),
                self.backend.get_length_ms(),
            )
        self._poll_timer.stop()
        self._viz_timer.stop()
        self.overlay.close()
        self.backend.shutdown()
        super().closeEvent(event)


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("VLC4MVC Cinema")
    app.setFont(QtGui.QFont("Segoe UI", 10))

    initial_file = sys.argv[1] if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]) else None
    win = VLC4MVCMainWindow(initial_file=initial_file)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
