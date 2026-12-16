"""
Obsidian Cinema Audio Player & Real-Time 60fps FFT Dynamic Visualizer for VLC4MVC-PC.
Driven by live PCM FFT snapshots from libvlc4mvc_viz_plugin.dll (zero mic permission, bit-exact audio).
"""
import json
import math
import os
import subprocess
import threading
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from library_manager import FFMPEG, FFPROBE, format_ms

VIZ_MODES = [
    ("spectrum", "Spectrum"),
    ("waveform", "Waveform"),
    ("orbital", "Orbital"),
    ("off", "Off"),
]


class ObsidianVisualizerCanvas(QtWidgets.QWidget):
    """60 fps Obsidian Cinema audio visualizer driven by real-time 48-band FFT + 64-pt waveform."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(260)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.mode_idx = 0
        self.bands = [0.0] * 48
        self.peaks = [0.0] * 48
        self.wave = [0.0] * 64
        self.levels = [0.0, 0.0, 0.0, 0.0]  # rms, bass, mid, high
        self.is_playing = False
        self.track_title = ""
        self._phase = 0.0
        self._last_seq = -1
        self._stale_frames = 0
        self._bitstream_active = False
        self._cover_pixmap: Optional[QtGui.QPixmap] = None
        self._bitstream_label = "HDMI BITSTREAM PASSTHROUGH"

    def set_cover_art(self, pixmap: Optional[QtGui.QPixmap], codec_label: str = ""):
        self._cover_pixmap = pixmap
        if codec_label:
            self._bitstream_label = f"HDMI BITSTREAM PASSTHROUGH  ·  {codec_label}"
        else:
            self._bitstream_label = "HDMI BITSTREAM PASSTHROUGH"
        self.update()

    def reset_stream_state(self):
        self._last_seq = -1
        self._stale_frames = 0
        self._bitstream_active = False
        self.update()

    @property
    def mode_key(self) -> str:
        return VIZ_MODES[self.mode_idx][0]

    @property
    def mode_label(self) -> str:
        return VIZ_MODES[self.mode_idx][1]

    def cycle_mode(self) -> str:
        self.mode_idx = (self.mode_idx + 1) % len(VIZ_MODES)
        self.update()
        return self.mode_label

    def update_snapshot(self, snap, playing: bool):
        self.is_playing = playing
        self._phase += 0.045
        fresh = False
        if snap is not None and playing:
            bands, wave, levels, seq = snap
            if seq > 0 and seq != self._last_seq:
                self._last_seq = seq
                self._stale_frames = 0
                self._bitstream_active = False
                fresh = True
            else:
                self._stale_frames += 1
        elif playing:
            self._stale_frames += 1
        else:
            self._stale_frames = 0

        if playing and self._stale_frames >= 28:
            self._bitstream_active = True

        if snap is not None and playing and (fresh or not self._bitstream_active):
            bands, wave, levels, _ = snap
            for i in range(48):
                target = max(0.0, min(1.0, bands[i]))
                self.bands[i] = self.bands[i] * 0.35 + target * 0.65
                if self.bands[i] >= self.peaks[i]:
                    self.peaks[i] = self.bands[i]
                else:
                    self.peaks[i] = max(0.0, self.peaks[i] - 0.012)
            for i in range(64):
                self.wave[i] = self.wave[i] * 0.35 + max(-1.0, min(1.0, wave[i])) * 0.65
            for i in range(4):
                self.levels[i] = self.levels[i] * 0.4 + max(0.0, min(1.0, levels[i])) * 0.6
        else:
            # Smooth idle decay when paused or in HDMI bitstream passthrough
            for i in range(48):
                self.bands[i] *= 0.86
                self.peaks[i] = max(0.0, self.peaks[i] - 0.015)
            for i in range(64):
                self.wave[i] *= 0.84
            for i in range(4):
                self.levels[i] *= 0.86
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if w <= 2 or h <= 2:
            return

        # Subtle Obsidian radial ambient glow reactive to bass
        bass = self.levels[1]
        bg_grad = QtGui.QRadialGradient(w * 0.5, h * 0.52, max(w, h) * 0.62)
        bg_grad.setColorAt(0.0, QtGui.QColor(14, int(34 + bass * 42), int(58 + bass * 58), 220))
        bg_grad.setColorAt(0.55, QtGui.QColor(10, 16, 28, 240))
        bg_grad.setColorAt(1.0, QtGui.QColor(7, 10, 18, 255))
        p.fillRect(self.rect(), bg_grad)

        # Glass frame border
        p.setPen(QtGui.QPen(QtGui.QColor(125, 211, 252, 34), 1.0))
        p.drawRoundedRect(QtCore.QRectF(1, 1, w - 2, h - 2), 20, 20)

        mode = self.mode_key
        if self._bitstream_active:
            self._paint_bitstream(p, w, h)
        elif mode == "spectrum":
            self._paint_spectrum(p, w, h)
        elif mode == "waveform":
            self._paint_waveform(p, w, h)
        elif mode == "orbital":
            self._paint_orbital(p, w, h)
        else:
            self._paint_minimal(p, w, h)

    def _band_color(self, idx: int, alpha: int = 235) -> QtGui.QColor:
        t = idx / 47.0
        if t < 0.55:
            u = t / 0.55
            r = int(56 + (139 - 56) * u)
            g = int(189 + (92 - 189) * u)
            b = int(248 + (246 - 248) * u)
        else:
            u = (t - 0.55) / 0.45
            r = int(139 + (251 - 139) * u)
            g = int(92 + (191 - 92) * u)
            b = int(246 + (36 - 246) * u)
        return QtGui.QColor(r, g, b, alpha)

    def _paint_spectrum(self, p: QtGui.QPainter, w: float, h: float):
        pad_x = max(28.0, w * 0.05)
        usable_w = w - 2 * pad_x
        base_y = h * 0.72
        max_bar_h = h * 0.56
        refl_h = h * 0.18
        n = 48
        step = usable_w / n
        bar_w = max(4.0, step * 0.68)

        # Subtle horizon line
        p.setPen(QtGui.QPen(QtGui.QColor(148, 163, 184, 42), 1.0))
        p.drawLine(QtCore.QPointF(pad_x, base_y), QtCore.QPointF(w - pad_x, base_y))

        for i in range(n):
            val = self.bands[i]
            bh = max(3.0, val * max_bar_h)
            x = pad_x + i * step + (step - bar_w) * 0.5
            col = self._band_color(i, 235)

            # Main glowing bar
            bar_grad = QtGui.QLinearGradient(x, base_y - bh, x, base_y)
            bar_grad.setColorAt(0.0, col.lighter(120))
            bar_grad.setColorAt(1.0, QtGui.QColor(col.red(), col.green(), col.blue(), 110))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(bar_grad)
            p.drawRoundedRect(QtCore.QRectF(x, base_y - bh, bar_w, bh), 3.0, 3.0)

            # Peak-hold cap
            pk = self.peaks[i]
            if pk > 0.02:
                py = base_y - pk * max_bar_h - 4.0
                p.setBrush(QtGui.QColor(248, 250, 252, 220))
                p.drawRoundedRect(QtCore.QRectF(x, py, bar_w, 3.0), 1.5, 1.5)

            # Soft glass floor reflection
            rh = max(2.0, val * refl_h)
            r_grad = QtGui.QLinearGradient(x, base_y + 2, x, base_y + 2 + rh)
            r_grad.setColorAt(0.0, QtGui.QColor(col.red(), col.green(), col.blue(), 70))
            r_grad.setColorAt(1.0, QtGui.QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(r_grad)
            p.drawRoundedRect(QtCore.QRectF(x, base_y + 2, bar_w, rh), 2.0, 2.0)

    def _paint_waveform(self, p: QtGui.QPainter, w: float, h: float):
        pad_x = max(28.0, w * 0.04)
        usable_w = w - 2 * pad_x
        cy = h * 0.5
        amp = h * 0.36
        n = len(self.wave)

        # Center baseline
        p.setPen(QtGui.QPen(QtGui.QColor(125, 211, 252, 36), 1.0))
        p.drawLine(QtCore.QPointF(pad_x, cy), QtCore.QPointF(w - pad_x, cy))

        # Soft fill ribbon + glowing stroke
        path = QtGui.QPainterPath()
        for i, s in enumerate(self.wave):
            x = pad_x + (i / (n - 1)) * usable_w
            y = cy - s * amp
            if i == 0:
                path.moveTo(x, y)
            else:
                prev_x = pad_x + ((i - 1) / (n - 1)) * usable_w
                prev_y = cy - self.wave[i - 1] * amp
                mx = (prev_x + x) * 0.5
                path.quadTo(prev_x, prev_y, mx, (prev_y + y) * 0.5)
        path.lineTo(w - pad_x, cy - self.wave[-1] * amp)

        # Outer aura stroke
        grad = QtGui.QLinearGradient(pad_x, 0, w - pad_x, 0)
        grad.setColorAt(0.0, QtGui.QColor(56, 189, 248, 240))
        grad.setColorAt(0.5, QtGui.QColor(167, 139, 250, 245))
        grad.setColorAt(1.0, QtGui.QColor(251, 191, 36, 240))
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, 55), 11.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawPath(path)
        p.setPen(QtGui.QPen(grad, 3.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawPath(path)

        # Mirrored subtle bass echo
        echo = QtGui.QPainterPath()
        for i, s in enumerate(self.wave):
            x = pad_x + (i / (n - 1)) * usable_w
            y = cy + s * amp * 0.42
            if i == 0:
                echo.moveTo(x, y)
            else:
                echo.lineTo(x, y)
        p.setPen(QtGui.QPen(QtGui.QColor(125, 211, 252, 80), 1.6))
        p.drawPath(echo)

    def _paint_orbital(self, p: QtGui.QPainter, w: float, h: float):
        cx, cy = w * 0.5, h * 0.5
        bass = self.levels[1]
        base_r = min(w, h) * 0.22 + bass * 18.0
        max_len = min(w, h) * 0.22

        # Outer reactive halo
        halo = QtGui.QRadialGradient(cx, cy, base_r + max_len * 0.9)
        halo.setColorAt(0.0, QtGui.QColor(56, 189, 248, int(40 + bass * 75)))
        halo.setColorAt(0.65, QtGui.QColor(139, 92, 246, int(20 + bass * 40)))
        halo.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QtCore.QPointF(cx, cy), base_r + max_len * 0.9, base_r + max_len * 0.9)

        # 48 radial frequency spokes
        n = 48
        for i in range(n):
            ang = (i / n) * 2.0 * math.pi - math.pi * 0.5 + self._phase * 0.12
            val = self.bands[i]
            r0 = base_r
            r1 = base_r + max(6.0, val * max_len)
            x0, y0 = cx + math.cos(ang) * r0, cy + math.sin(ang) * r0
            x1, y1 = cx + math.cos(ang) * r1, cy + math.sin(ang) * r1
            col = self._band_color(i, 235)
            p.setPen(QtGui.QPen(col, 4.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(x0, y0), QtCore.QPointF(x1, y1))

        # Inner obsidian disc emblem
        p.setBrush(QtGui.QColor(10, 16, 28, 235))
        p.setPen(QtGui.QPen(QtGui.QColor(125, 211, 252, 160), 2.0))
        p.drawEllipse(QtCore.QPointF(cx, cy), base_r - 4.0, base_r - 4.0)
        p.setPen(QtGui.QColor("#E2E8F0"))
        p.setFont(QtGui.QFont("Segoe UI", 26, QtGui.QFont.Bold))
        p.drawText(
            QtCore.QRectF(cx - base_r, cy - base_r, base_r * 2, base_r * 2),
            QtCore.Qt.AlignCenter,
            "♪",
        )

    def _paint_bitstream(self, p: QtGui.QPainter, w: float, h: float):
        """Bitstream Passthrough centerpiece: aspect-preserving cover art + breathing aura + pill."""
        cx = w * 0.5
        pulse = 0.5 + 0.5 * math.sin(self._phase * 0.55)
        pill_h = 28.0
        pill_gap = 18.0
        pad_top = 24.0
        pad_bot = 22.0
        max_w = w * 0.82
        max_h = max(140.0, h - pad_top - pad_bot - pill_h - pill_gap)

        pix = self._cover_pixmap
        if pix and not pix.isNull():
            iw, ih = float(pix.width()), float(pix.height())
            fit_scale = min(max_w / iw, max_h / ih)
            # Shrink if larger than panel; cap upscale at 1.35x so tiny covers only blow up slightly
            scale = min(fit_scale, 1.35)
            draw_w, draw_h = iw * scale, ih * scale
        else:
            draw_w = draw_h = min(max_w, max_h) * 0.72

        total_h = draw_h + pill_gap + pill_h
        top_y = (h - total_h) * 0.5
        cy = top_y + draw_h * 0.5
        halo_r = max(draw_w, draw_h) * (0.68 + pulse * 0.08)

        halo = QtGui.QRadialGradient(cx, cy, halo_r)
        halo.setColorAt(0.0, QtGui.QColor(56, 189, 248, int(65 + pulse * 45)))
        halo.setColorAt(0.58, QtGui.QColor(99, 102, 241, int(38 + pulse * 28)))
        halo.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QtCore.QPointF(cx, cy), halo_r, halo_r)

        art_rect = QtCore.QRectF(cx - draw_w * 0.5, top_y, draw_w, draw_h)
        path = QtGui.QPainterPath()
        path.addRoundedRect(art_rect, 14.0, 14.0)
        p.save()
        p.setClipPath(path)
        if pix and not pix.isNull():
            scaled = pix.scaled(
                int(round(draw_w)), int(round(draw_h)),
                QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation,
            )
            p.drawPixmap(art_rect, scaled, QtCore.QRectF(scaled.rect()))
        else:
            p.fillRect(art_rect, QtGui.QColor(15, 23, 42, 235))
            p.setPen(QtGui.QColor("#7DD3FC"))
            p.setFont(QtGui.QFont("Segoe UI", 48, QtGui.QFont.Bold))
            p.drawText(art_rect, QtCore.Qt.AlignCenter, "♪")
        p.restore()

        p.setPen(QtGui.QPen(QtGui.QColor(125, 211, 252, 95), 1.4))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(art_rect, 14.0, 14.0)

        # Status pill underneath album art
        font = QtGui.QFont("Segoe UI", 10, QtGui.QFont.Bold)
        p.setFont(font)
        fm = QtGui.QFontMetricsF(font)
        tw = fm.horizontalAdvance(self._bitstream_label)
        pill_w = min(w - 40.0, tw + 34.0)
        pill_rect = QtCore.QRectF(cx - pill_w * 0.5, art_rect.bottom() + pill_gap, pill_w, pill_h)
        p.setBrush(QtGui.QColor(12, 42, 66, 200))
        p.setPen(QtGui.QPen(QtGui.QColor(56, 189, 248, 150), 1.1))
        p.drawRoundedRect(pill_rect, 14.0, 14.0)
        p.setPen(QtGui.QColor("#7DD3FC"))
        p.drawText(pill_rect, QtCore.Qt.AlignCenter, self._bitstream_label)

    def _paint_minimal(self, p: QtGui.QPainter, w: float, h: float):
        cx, cy = w * 0.5, h * 0.5
        r = min(w, h) * 0.24
        p.setBrush(QtGui.QColor(15, 23, 42, 210))
        p.setPen(QtGui.QPen(QtGui.QColor(148, 163, 184, 70), 1.5))
        p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
        p.setPen(QtGui.QColor("#7DD3FC"))
        p.setFont(QtGui.QFont("Segoe UI", 42, QtGui.QFont.Bold))
        p.drawText(QtCore.QRectF(cx - r, cy - r, r * 2, r * 2), QtCore.Qt.AlignCenter, "♪")


class ObsidianAudioPlayerWidget(QtWidgets.QWidget):
    """Full Obsidian Cinema Audio Player with Play/Pause, Stop, Prev, Next, Seekbar, Queue, and Dynamic Visualizer."""

    prevRequested = QtCore.Signal()
    togglePauseRequested = QtCore.Signal()
    stopRequested = QtCore.Signal()
    nextRequested = QtCore.Signal()
    seekRequested = QtCore.Signal(int)
    trackIndexRequested = QtCore.Signal(int)
    _metaReady = QtCore.Signal(str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._duration_ms = 0
        self._seeking = False
        self._current_path = ""
        self._metaReady.connect(self._apply_track_meta)
        self._build_ui()

    def _build_ui(self):
        self.setStyleSheet("background-color: #070B14; color: #F8FAFC;")
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(42, 28, 42, 28)
        root.setSpacing(18)

        # Top header bar (Track meta + Back/Stop hint)
        top = QtWidgets.QHBoxLayout()
        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(4)

        self.lbl_kicker = QtWidgets.QLabel("OBSIDIAN AUDIO  ·  LIVE FFT VISUALIZER")
        self.lbl_kicker.setStyleSheet(
            "color: #38BDF8; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; letter-spacing: 2px; background: transparent;"
        )
        self.lbl_title = QtWidgets.QLabel("No Audio Loaded")
        self.lbl_title.setStyleSheet(
            "color: #F8FAFC; font-family: 'Segoe UI'; font-size: 28px; font-weight: 800; background: transparent;"
        )
        self.lbl_subtitle = QtWidgets.QLabel("")
        self.lbl_subtitle.setStyleSheet(
            "color: #94A3B8; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; background: transparent;"
        )
        title_col.addWidget(self.lbl_kicker)
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_subtitle)
        top.addLayout(title_col, 1)

        self.lbl_badge = QtWidgets.QLabel("AUDIO")
        self.lbl_badge.setStyleSheet(
            "background-color: rgba(12, 62, 88, 220); color: #7DD3FC; border: 1px solid rgba(56,189,248,160);"
            " border-radius: 14px; padding: 6px 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800;"
        )
        top.addWidget(self.lbl_badge, 0, QtCore.Qt.AlignTop)
        root.addLayout(top)

        # Center split: Dynamic Visualizer (left/main) + Folder Track Queue (right)
        mid = QtWidgets.QHBoxLayout()
        mid.setSpacing(20)

        self.viz = ObsidianVisualizerCanvas(self)
        mid.addWidget(self.viz, 3)

        queue_box = QtWidgets.QFrame(self)
        queue_box.setMinimumWidth(280)
        queue_box.setMaximumWidth(360)
        queue_box.setStyleSheet(
            "QFrame { background-color: rgba(15, 23, 42, 185); border: 1px solid rgba(255,255,255,24); border-radius: 16px; }"
        )
        q_lay = QtWidgets.QVBoxLayout(queue_box)
        q_lay.setContentsMargins(14, 14, 14, 14)
        q_lay.setSpacing(8)
        self.lbl_queue_hdr = QtWidgets.QLabel("FOLDER QUEUE")
        self.lbl_queue_hdr.setStyleSheet(
            "color: #7DD3FC; font-family: 'Segoe UI'; font-size: 11px; font-weight: 800; letter-spacing: 1.5px; border: none; background: transparent;"
        )
        q_lay.addWidget(self.lbl_queue_hdr)

        self.queue_list = QtWidgets.QListWidget(queue_box)
        self.queue_list.setStyleSheet(
            "QListWidget { background: transparent; border: none; color: #CBD5E1; font-family: 'Segoe UI'; font-size: 13px; outline: none; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 8px; }"
            "QListWidget::item:selected { background-color: rgba(56, 189, 248, 55); color: #FFFFFF; font-weight: 700; }"
            "QListWidget::item:hover { background-color: rgba(255, 255, 255, 18); }"
        )
        self.queue_list.itemActivated.connect(self._on_queue_activated)
        self.queue_list.itemClicked.connect(self._on_queue_activated)
        q_lay.addWidget(self.queue_list, 1)
        mid.addWidget(queue_box, 1)
        root.addLayout(mid, 1)

        # Progress bar row
        prog_row = QtWidgets.QHBoxLayout()
        prog_row.setSpacing(12)
        self.lbl_elapsed = QtWidgets.QLabel("00:00")
        self.lbl_elapsed.setStyleSheet("color: #E2E8F0; font-family: 'Consolas', monospace; font-size: 13px; font-weight: 700; background: transparent;")
        self.lbl_total = QtWidgets.QLabel("00:00")
        self.lbl_total.setStyleSheet("color: #94A3B8; font-family: 'Consolas', monospace; font-size: 13px; font-weight: 700; background: transparent;")

        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, self)
        self.slider.setRange(0, 1000)
        self.slider.setStyleSheet(
            "QSlider::groove:horizontal { height: 6px; background: rgba(148,163,184,55); border-radius: 3px; }"
            "QSlider::sub-page:horizontal { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #38BDF8, stop:1 #A78BFA); border-radius: 3px; }"
            "QSlider::handle:horizontal { width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; background: #F8FAFC; border: 2px solid #38BDF8; }"
        )
        self.slider.sliderPressed.connect(self._on_seek_start)
        self.slider.sliderReleased.connect(self._on_seek_end)

        prog_row.addWidget(self.lbl_elapsed)
        prog_row.addWidget(self.slider, 1)
        prog_row.addWidget(self.lbl_total)
        root.addLayout(prog_row)

        # Bottom glass transport dock: balanced slim cinema scale (65" TV to 120" projector)
        dock = QtWidgets.QFrame(self)
        dock.setStyleSheet(
            "QFrame { background-color: rgba(15, 23, 42, 220); border: 1px solid rgba(255,255,255,28); border-radius: 16px; }"
        )
        d_lay = QtWidgets.QHBoxLayout(dock)
        d_lay.setContentsMargins(16, 8, 16, 8)
        d_lay.setSpacing(8)

        btn_css = (
            "QPushButton { background-color: rgba(30, 41, 59, 210); color: #E2E8F0; border: 1px solid rgba(255,255,255,34);"
            " border-radius: 11px; padding: 6px 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover, QPushButton:focus { background-color: #38BDF8; color: #070B14; border-color: #7DD3FC; }"
        )
        play_css = (
            "QPushButton { background-color: #38BDF8; color: #070B14; border: 1px solid #7DD3FC;"
            " border-radius: 12px; padding: 7px 20px; font-family: 'Segoe UI'; font-size: 12.5px; font-weight: 800; }"
            "QPushButton:hover, QPushButton:focus { background-color: #7DD3FC; color: #070B14; }"
        )
        stop_css = (
            "QPushButton { background-color: rgba(127, 29, 29, 210); color: #FECACA; border: 1px solid rgba(248,113,113,130);"
            " border-radius: 11px; padding: 6px 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover, QPushButton:focus { background-color: #EF4444; color: #FFFFFF; }"
        )

        self.btn_prev = QtWidgets.QPushButton("⏮  Previous", dock)
        self.btn_prev.setStyleSheet(btn_css)
        self.btn_prev.clicked.connect(self.prevRequested.emit)

        self.btn_play = QtWidgets.QPushButton("⏸  Pause", dock)
        self.btn_play.setStyleSheet(play_css)
        self.btn_play.clicked.connect(self.togglePauseRequested.emit)

        self.btn_stop = QtWidgets.QPushButton("■  Stop", dock)
        self.btn_stop.setStyleSheet(stop_css)
        self.btn_stop.clicked.connect(self.stopRequested.emit)

        self.btn_next = QtWidgets.QPushButton("Next  ⏭", dock)
        self.btn_next.setStyleSheet(btn_css)
        self.btn_next.clicked.connect(self.nextRequested.emit)

        self.btn_viz = QtWidgets.QPushButton("✦  Visualizer: Spectrum", dock)
        self.btn_viz.setStyleSheet(btn_css)
        self.btn_viz.clicked.connect(self.cycle_visualizer)

        d_lay.addStretch(1)
        d_lay.addWidget(self.btn_prev)
        d_lay.addWidget(self.btn_play)
        d_lay.addWidget(self.btn_stop)
        d_lay.addWidget(self.btn_next)
        d_lay.addSpacing(12)
        d_lay.addWidget(self.btn_viz)
        d_lay.addStretch(1)
        root.addWidget(dock)

    def cycle_visualizer(self):
        label = self.viz.cycle_mode()
        self.btn_viz.setText(f"✦  Visualizer: {label}")

    def set_playlist(self, tracks: List[str], current_idx: int):
        self.queue_list.blockSignals(True)
        self.queue_list.clear()
        for i, p in enumerate(tracks):
            name = os.path.splitext(os.path.basename(p))[0]
            self.queue_list.addItem(f"{i + 1:02d}.  {name}")
        if 0 <= current_idx < len(tracks):
            self.queue_list.setCurrentRow(current_idx)
            cur = tracks[current_idx]
            self._current_path = cur
            folder = os.path.basename(os.path.dirname(cur)) or os.path.dirname(cur)
            ext = os.path.splitext(cur)[1].lstrip(".").upper() or "AUDIO"
            self.lbl_title.setText(os.path.splitext(os.path.basename(cur))[0])
            self.lbl_subtitle.setText(f"{folder}  ·  Track {current_idx + 1} of {len(tracks)}")
            self.lbl_badge.setText(ext)
            self.lbl_queue_hdr.setText(f"FOLDER QUEUE ({len(tracks)})")
            self.viz.track_title = os.path.splitext(os.path.basename(cur))[0]
            self.viz.reset_stream_state()
            self.viz.set_cover_art(None, "")
            threading.Thread(target=self._probe_track_meta, args=(cur,), daemon=True).start()
        self.queue_list.blockSignals(False)

    def _probe_track_meta(self, path: str):
        codec_label = ""
        img_bytes = None
        try:
            if os.path.isfile(FFPROBE):
                out = subprocess.check_output(
                    [
                        FFPROBE, "-v", "error", "-select_streams", "a:0",
                        "-show_entries", "stream=codec_name,profile,channels,sample_rate",
                        "-of", "json", path,
                    ],
                    timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                streams = json.loads(out.decode("utf-8", errors="ignore")).get("streams") or []
                if streams:
                    st = streams[0]
                    prof = (st.get("profile") or "").strip()
                    cname = (st.get("codec_name") or "").upper()
                    ch = st.get("channels") or 0
                    sr = st.get("sample_rate") or ""
                    if "atmos" in prof.lower():
                        codec_label = "DOLBY ATMOS"
                    elif cname:
                        codec_label = cname
                    if ch >= 8:
                        codec_label += " 7.1"
                    elif ch == 6:
                        codec_label += " 5.1"
                    if sr:
                        try:
                            codec_label += f" · {int(sr) // 1000} kHz"
                        except Exception:
                            pass
        except Exception:
            pass

        # 1) Try embedded cover art via ffmpeg (fast single-frame MJPEG/PNG read)
        try:
            if os.path.isfile(FFMPEG):
                raw = subprocess.check_output(
                    [
                        FFMPEG, "-v", "error", "-i", path,
                        "-an", "-vcodec", "mjpeg", "-vframes", "1", "-f", "image2pipe", "-",
                    ],
                    timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if raw and len(raw) > 256:
                    img_bytes = raw
        except Exception:
            pass

        # 2) Fallback: folder cover image (folder.jpg / cover.jpg / Artwork/*)
        if not img_bytes:
            folder = os.path.dirname(path)
            candidates = [
                os.path.join(folder, n)
                for n in ("cover.jpg", "folder.jpg", "front.jpg", "cover.png", "folder.png")
            ]
            art_dir = os.path.join(folder, "Artwork")
            if os.path.isdir(art_dir):
                try:
                    for fn in sorted(os.listdir(art_dir)):
                        if fn.lower().endswith((".jpg", ".jpeg", ".png")):
                            candidates.append(os.path.join(art_dir, fn))
                            break
                except Exception:
                    pass
            for c in candidates:
                if os.path.isfile(c):
                    try:
                        with open(c, "rb") as fh:
                            img_bytes = fh.read()
                        break
                    except Exception:
                        pass

        self._metaReady.emit(path, img_bytes, codec_label)

    def _apply_track_meta(self, path: str, img_bytes, codec_label: str):
        if path != self._current_path:
            return
        pix = None
        if img_bytes:
            p = QtGui.QPixmap()
            if p.loadFromData(img_bytes):
                pix = p
        self.viz.set_cover_art(pix, codec_label)
        if codec_label:
            self.lbl_badge.setText(codec_label)

    def update_playback_state(self, pos_ms: int, dur_ms: int, playing: bool, snap):
        self._duration_ms = max(0, dur_ms)
        self.lbl_elapsed.setText(format_ms(pos_ms))
        self.lbl_total.setText(format_ms(dur_ms))
        self.btn_play.setText("⏸  Pause" if playing else "▶  Play")
        if not self._seeking and dur_ms > 0:
            val = int(max(0, min(1000, (pos_ms * 1000) // dur_ms)))
            self.slider.setValue(val)
        self.viz.update_snapshot(snap, playing)
        if self.viz._bitstream_active:
            self.lbl_kicker.setText("OBSIDIAN AUDIO  ·  HDMI BITSTREAM PASSTHROUGH")
            self.btn_viz.setText("✦  Bitstream")
        else:
            self.lbl_kicker.setText("OBSIDIAN AUDIO  ·  LIVE FFT VISUALIZER")
            self.btn_viz.setText(f"✦  Visualizer: {self.viz.mode_label}")

    def _on_seek_start(self):
        self._seeking = True

    def _on_seek_end(self):
        self._seeking = False
        if self._duration_ms > 0:
            target = int((self.slider.value() / 1000.0) * self._duration_ms)
            self.seekRequested.emit(target)

    def _on_queue_activated(self, item: QtWidgets.QListWidgetItem):
        row = self.queue_list.row(item)
        if row >= 0:
            self.trackIndexRequested.emit(row)
