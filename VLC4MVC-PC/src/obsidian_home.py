"""
Obsidian Cinema Wall Home Screen & Settings UI for VLC4MVC-PC (PySide6).

Matches the approved Android TV Obsidian Cinema Wall aesthetic:
- Floating top pill navigation (3D Library | Folders / NAS | History | Settings)
- Prominent top-right one-click 3D UI toggle pill
- Full-bleed dark-vignetted Hero Spotlight with contextual "Play in 3D" + "Play in 2D" + "Resume"
- Exact 6-cards-across responsive bottom movie shelf with background FFprobe + thumbnail loading
"""
import os
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from libvlc_backend import OUTPUT_MODES
from library_manager import AppConfig, MediaItem, format_ms, format_size
from stereo_ui import StereoUiController


class _ProbeWorker(QtCore.QThread):
    itemReady = QtCore.Signal(object)

    def __init__(self, config: AppConfig, items: List[MediaItem], parent=None):
        super().__init__(parent)
        self.config = config
        self.items = list(items)
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        for item in self.items:
            if self._stop:
                return
            needs_probe = not self.config.meta_cache.get(item.path, {}).get("probed")
            needs_thumb = not os.path.isfile(self.config.thumb_path_for(item.path))
            if not needs_probe and not needs_thumb:
                continue
            updated = self.config.probe_and_cache(item)
            if not self._stop:
                self.itemReady.emit(updated)


class MovieCardWidget(QtWidgets.QFrame):
    selected = QtCore.Signal(int)
    activated = QtCore.Signal(int)

    def __init__(self, index: int, item: MediaItem, parent=None):
        super().__init__(parent)
        self.index = index
        self.item = item
        self._is_selected = False
        self._pixmap: Optional[QtGui.QPixmap] = None
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self._load_pixmap()
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)

    def update_item(self, item: MediaItem):
        self.item = item
        self._load_pixmap()
        self.update()

    def _load_pixmap(self):
        if self.item.thumb_path and os.path.isfile(self.item.thumb_path):
            pm = QtGui.QPixmap(self.item.thumb_path)
            if not pm.isNull():
                self._pixmap = pm
                return
        self._pixmap = None

    def set_selected(self, sel: bool):
        if self._is_selected != sel:
            self._is_selected = sel
            self.update()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.selected.emit(self.index)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.activated.emit(self.index)
        super().mouseDoubleClickEvent(event)

    def enterEvent(self, event):
        self.selected.emit(self.index)
        super().enterEvent(event)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        rect = QtCore.QRectF(1.5, 1.5, w - 3.0, h - 3.0)
        radius = 12.0

        # Card clipping path
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.save()
        p.setClipPath(clip)

        # Card background
        p.fillRect(rect, QtGui.QColor("#111722"))

        # Top 16:9 thumbnail zone (~68% of card height)
        thumb_h = int(round(h * 0.67))
        thumb_rect = QtCore.QRectF(0, 0, w, thumb_h)

        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                int(w), thumb_h,
                QtCore.Qt.KeepAspectRatioByExpanding,
                QtCore.Qt.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(w)) // 2)
            sy = max(0, (scaled.height() - thumb_h) // 2)
            p.drawPixmap(
                thumb_rect,
                scaled,
                QtCore.QRectF(sx, sy, w, thumb_h),
            )
        else:
            grad = QtGui.QLinearGradient(0, 0, w, thumb_h)
            grad.setColorAt(0.0, QtGui.QColor("#18283E"))
            grad.setColorAt(1.0, QtGui.QColor("#0B111B"))
            p.fillRect(thumb_rect, grad)
            # Subtle film emblem
            p.setPen(QtGui.QColor(110, 175, 225, 95))
            f_icon = QtGui.QFont("Segoe UI", 16, QtGui.QFont.Bold)
            p.setFont(f_icon)
            p.drawText(thumb_rect, QtCore.Qt.AlignCenter, "3D MVC" if self.item.is_mvc_3d else "VIDEO")

        # Subtle bottom gradient fade on thumbnail
        fade = QtGui.QLinearGradient(0, thumb_h - 32, 0, thumb_h)
        fade.setColorAt(0.0, QtGui.QColor(17, 23, 34, 0))
        fade.setColorAt(1.0, QtGui.QColor(17, 23, 34, 240))
        p.fillRect(QtCore.QRectF(0, thumb_h - 32, w, 32), fade)

        # Top-right badge pill ("3D · ATMOS" / "3D MVC" / "2D")
        if self.item.is_mvc_3d:
            badge_text = f"3D · {self.item.audio_badge}" if self.item.audio_badge else "3D MVC"
            badge_bg = QtGui.QColor(10, 26, 40, 220)
            badge_fg = QtGui.QColor("#66E3FF")
            badge_border = QtGui.QColor(72, 200, 245, 170)
        else:
            badge_text = self.item.audio_badge or "2D"
            badge_bg = QtGui.QColor(22, 28, 38, 215)
            badge_fg = QtGui.QColor("#CBD5E1")
            badge_border = QtGui.QColor(148, 163, 184, 110)

        f_badge = QtGui.QFont("Segoe UI", 8, QtGui.QFont.Bold)
        p.setFont(f_badge)
        fm_b = QtGui.QFontMetrics(f_badge)
        bw = fm_b.horizontalAdvance(badge_text) + 14
        bh = 20
        brect = QtCore.QRectF(w - bw - 8, 8, bw, bh)
        p.setBrush(badge_bg)
        p.setPen(QtGui.QPen(badge_border, 1.0))
        p.drawRoundedRect(brect, 6.0, 6.0)
        p.setPen(badge_fg)
        p.drawText(brect, QtCore.Qt.AlignCenter, badge_text)

        # Resume progress bar along bottom edge of thumbnail
        if self.item.resume_ms > 5000 and self.item.duration_ms > 0:
            frac = max(0.02, min(1.0, self.item.resume_ms / float(self.item.duration_ms)))
            p.fillRect(QtCore.QRectF(0, thumb_h - 3, w, 3), QtGui.QColor(255, 255, 255, 38))
            p.fillRect(QtCore.QRectF(0, thumb_h - 3, w * frac, 3), QtGui.QColor("#38BDF8"))

        # Footer text area
        footer_y = thumb_h + 6
        f_title = QtGui.QFont("Segoe UI", 10, QtGui.QFont.DemiBold)
        p.setFont(f_title)
        p.setPen(QtGui.QColor("#F8FAFC"))
        fm_t = QtGui.QFontMetrics(f_title)
        title_elided = fm_t.elidedText(self.item.title, QtCore.Qt.ElideRight, int(w - 20))
        p.drawText(QtCore.QRectF(10, footer_y, w - 20, 22), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, title_elided)

        # Subtitle metadata
        meta_parts = []
        if self.item.duration_ms > 0:
            mins = self.item.duration_ms // 60000
            h_part, m_part = divmod(mins, 60)
            meta_parts.append(f"{h_part}h {m_part:02d}m" if h_part else f"{m_part}m")
        if self.item.is_mvc_3d:
            meta_parts.append("MVC 3D")
        if self.item.chapters_count > 0:
            meta_parts.append(f"{self.item.chapters_count} ch")
        elif self.item.size_bytes > 0:
            meta_parts.append(format_size(self.item.size_bytes))
        meta_str = " · ".join(meta_parts) if meta_parts else self.item.folder_label

        f_meta = QtGui.QFont("Segoe UI", 8)
        p.setFont(f_meta)
        p.setPen(QtGui.QColor("#8B9BB4"))
        fm_m = QtGui.QFontMetrics(f_meta)
        meta_elided = fm_m.elidedText(meta_str, QtCore.Qt.ElideRight, int(w - 20))
        p.drawText(QtCore.QRectF(10, footer_y + 21, w - 20, 18), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, meta_elided)

        p.restore()

        # Selection / focus border ring
        if self._is_selected:
            pen = QtGui.QPen(QtGui.QColor("#7DD3FC"), 2.4)
        else:
            pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 26), 1.0)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRoundedRect(rect, radius, radius)
        p.end()


class ObsidianHomeWidget(QtWidgets.QWidget):
    playRequested = QtCore.Signal(str, bool, int, bool)  # (path, play_in_3d, start_ms, bd_menu)
    openFileRequested = QtCore.Signal()
    passthroughChanged = QtCore.Signal(bool)
    subScaleChanged = QtCore.Signal(int)

    def __init__(self, config: AppConfig, stereo_ctrl: StereoUiController, parent=None):
        super().__init__(parent)
        self.config = config
        self.stereo_ctrl = stereo_ctrl
        self.items: List[MediaItem] = []
        self.cards: List[MovieCardWidget] = []
        self.selected_idx: int = 0
        self.active_tab: str = "library"
        self.active_folder_filter: Optional[str] = None
        self._backdrop_pm: Optional[QtGui.QPixmap] = None
        self._worker: Optional[_ProbeWorker] = None

        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self._build_ui()
        self.stereo_ctrl.modeChanged.connect(self._sync_3d_pill)
        self._sync_3d_pill(self.stereo_ctrl.mode)
        self.refresh_library()

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(36, 22, 36, 22)
        root.setSpacing(12)

        # ── TOP HEADER BAR ─────────────────────────────────────────────────
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(16)

        # Brand Logo
        brand_box = QtWidgets.QHBoxLayout()
        brand_box.setSpacing(8)
        dot = QtWidgets.QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet("background-color: #38BDF8; border-radius: 3px;")
        brand_title = QtWidgets.QLabel("VLC4MVC")
        brand_title.setStyleSheet("color: #F8FAFC; font-family: 'Segoe UI'; font-size: 17px; font-weight: 800; letter-spacing: 1px;")
        brand_sub = QtWidgets.QLabel("CINEMA · PC")
        brand_sub.setStyleSheet("color: #7C8FA6; font-family: 'Segoe UI'; font-size: 11px; font-weight: 600; letter-spacing: 1.5px;")
        brand_box.addWidget(dot)
        brand_box.addWidget(brand_title)
        brand_box.addWidget(brand_sub)
        top.addLayout(brand_box)

        top.addStretch(1)

        # Floating Center Nav Pill
        nav_frame = QtWidgets.QFrame()
        nav_frame.setStyleSheet(
            "QFrame { background-color: rgba(15, 22, 34, 210); border: 1px solid rgba(255,255,255,28); border-radius: 21px; }"
        )
        nav_lay = QtWidgets.QHBoxLayout(nav_frame)
        nav_lay.setContentsMargins(6, 5, 6, 5)
        nav_lay.setSpacing(4)

        self.nav_buttons = {}
        for key, label in (
            ("library", "3D Library"),
            ("folders", "Folders / NAS"),
            ("history", "History"),
            ("settings", "Settings"),
        ):
            btn = QtWidgets.QPushButton(label)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda _=False, k=key: self.switch_tab(k))
            nav_lay.addWidget(btn)
            self.nav_buttons[key] = btn
        top.addWidget(nav_frame)

        top.addStretch(1)

        # Top-Right Controls: Open File + Prominent 3D UI Toggle Pill
        self.btn_open_top = QtWidgets.QPushButton("Open File")
        self.btn_open_top.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_open_top.setFixedHeight(38)
        self.btn_open_top.setStyleSheet(
            "QPushButton { background-color: rgba(18, 26, 40, 210); color: #E2E8F0; border: 1px solid rgba(255,255,255,34);"
            " border-radius: 19px; padding: 0 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(35, 50, 74, 230); border-color: #7DD3FC; }"
        )
        self.btn_open_top.clicked.connect(self.openFileRequested.emit)
        top.addWidget(self.btn_open_top)

        self.btn_3d_toggle = QtWidgets.QPushButton("3D UI: OFF (TAB)")
        self.btn_3d_toggle.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_3d_toggle.setFixedHeight(38)
        self.btn_3d_toggle.clicked.connect(self._on_toggle_3d_clicked)
        top.addWidget(self.btn_3d_toggle)

        root.addLayout(top)

        # ── MAIN STACKED PAGES (Cinema Wall vs Folders vs Settings) ────────
        self.stack = QtWidgets.QStackedWidget()
        self.stack.setStyleSheet("background: transparent;")
        root.addWidget(self.stack, 1)

        # Page 0: Obsidian Cinema Wall (Library / History / Filtered Folder)
        self.page_cinema = QtWidgets.QWidget()
        self.page_cinema.setStyleSheet("background: transparent;")
        cin_lay = QtWidgets.QVBoxLayout(self.page_cinema)
        cin_lay.setContentsMargins(0, 14, 0, 0)
        cin_lay.setSpacing(10)

        # Hero Spotlight Section
        hero_wrap = QtWidgets.QVBoxLayout()
        hero_wrap.setSpacing(10)

        self.lbl_kicker = QtWidgets.QLabel("3D MOVIES · READY FOR BITSTREAM")
        self.lbl_kicker.setStyleSheet(
            "color: #5ED3F3; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700; letter-spacing: 2px;"
        )
        hero_wrap.addWidget(self.lbl_kicker)

        self.lbl_hero_title = QtWidgets.QLabel("VLC4MVC Cinema")
        self.lbl_hero_title.setWordWrap(True)
        self.lbl_hero_title.setMaximumWidth(860)
        self.lbl_hero_title.setStyleSheet(
            "color: #FFFFFF; font-family: 'Segoe UI'; font-size: 42px; font-weight: 800;"
        )
        hero_wrap.addWidget(self.lbl_hero_title)

        # Metadata Badges Row
        self.badges_layout = QtWidgets.QHBoxLayout()
        self.badges_layout.setSpacing(8)
        self.badges_layout.setAlignment(QtCore.Qt.AlignLeft)
        hero_wrap.addLayout(self.badges_layout)

        self.lbl_hero_desc = QtWidgets.QLabel(
            "Native edge264-mvc Full-Resolution 3D decoding with WASAPI Dolby Atmos & DTS-HD MA passthrough."
        )
        self.lbl_hero_desc.setWordWrap(True)
        self.lbl_hero_desc.setMaximumWidth(640)
        self.lbl_hero_desc.setStyleSheet(
            "color: #B4C3D8; font-family: 'Segoe UI'; font-size: 13px; line-height: 1.45;"
        )
        hero_wrap.addWidget(self.lbl_hero_desc)

        hero_wrap.addSpacing(4)

        # Action Buttons Row (Play in 3D, Play in 2D, Resume, Chapters)
        cta_row = QtWidgets.QHBoxLayout()
        cta_row.setSpacing(12)
        cta_row.setAlignment(QtCore.Qt.AlignLeft)

        self.btn_play_3d = QtWidgets.QPushButton("▶   Play in 3D")
        self.btn_play_3d.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_play_3d.setFixedHeight(44)
        self.btn_play_3d.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #090D16; border: 2px solid #7DD3FC; border-radius: 10px;"
            " padding: 0 26px; font-family: 'Segoe UI'; font-size: 14px; font-weight: 800; }"
            "QPushButton:hover { background-color: #E0F2FE; }"
        )
        self.btn_play_3d.clicked.connect(self._on_play_primary)
        cta_row.addWidget(self.btn_play_3d)

        self.btn_play_alt_iso = QtWidgets.QPushButton("▶   Direct Feature (3D)")
        self.btn_play_alt_iso.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_play_alt_iso.setFixedHeight(44)
        self.btn_play_alt_iso.setStyleSheet(
            "QPushButton { background-color: rgba(14, 52, 78, 225); color: #E0F2FE; border: 1px solid #38BDF8;"
            " border-radius: 10px; padding: 0 20px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: rgba(20, 74, 108, 240); color: #FFFFFF; }"
        )
        self.btn_play_alt_iso.clicked.connect(self._on_play_alt_iso)
        self.btn_play_alt_iso.hide()
        cta_row.addWidget(self.btn_play_alt_iso)

        self.btn_play_2d = QtWidgets.QPushButton("▶   Play in 2D")
        self.btn_play_2d.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_play_2d.setFixedHeight(44)
        self.btn_play_2d.setStyleSheet(
            "QPushButton { background-color: rgba(24, 33, 49, 220); color: #F1F5F9; border: 1px solid rgba(255,255,255,44);"
            " border-radius: 10px; padding: 0 22px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: rgba(42, 58, 84, 240); border-color: #7DD3FC; }"
        )
        self.btn_play_2d.clicked.connect(self._on_play_2d)
        cta_row.addWidget(self.btn_play_2d)

        self.btn_resume = QtWidgets.QPushButton("Resume · 00:00")
        self.btn_resume.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_resume.setFixedHeight(44)
        self.btn_resume.setStyleSheet(
            "QPushButton { background-color: rgba(24, 33, 49, 210); color: #E2E8F0; border: 1px solid rgba(255,255,255,36);"
            " border-radius: 10px; padding: 0 20px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; }"
            "QPushButton:hover { background-color: rgba(42, 58, 84, 235); border-color: #7DD3FC; }"
        )
        self.btn_resume.clicked.connect(self._on_resume)
        cta_row.addWidget(self.btn_resume)

        self.btn_chapters_info = QtWidgets.QPushButton("Chapters")
        self.btn_chapters_info.setEnabled(False)
        self.btn_chapters_info.setFixedHeight(44)
        self.btn_chapters_info.setStyleSheet(
            "QPushButton { background-color: rgba(18, 25, 38, 175); color: #94A3B8; border: 1px solid rgba(255,255,255,22);"
            " border-radius: 10px; padding: 0 18px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
        )
        cta_row.addWidget(self.btn_chapters_info)

        hero_wrap.addLayout(cta_row)
        cin_lay.addLayout(hero_wrap)
        cin_lay.addStretch(1)

        # Bottom Shelf Header
        shelf_hdr = QtWidgets.QHBoxLayout()
        self.lbl_shelf_title = QtWidgets.QLabel("3D Movies")
        self.lbl_shelf_title.setStyleSheet(
            "color: #F8FAFC; font-family: 'Segoe UI'; font-size: 17px; font-weight: 700;"
        )
        self.lbl_shelf_meta = QtWidgets.QLabel("")
        self.lbl_shelf_meta.setStyleSheet(
            "color: #7C8FA6; font-family: 'Segoe UI'; font-size: 12px; font-weight: 500;"
        )
        shelf_hdr.addWidget(self.lbl_shelf_title)
        shelf_hdr.addStretch(1)
        shelf_hdr.addWidget(self.lbl_shelf_meta)
        cin_lay.addLayout(shelf_hdr)

        # Horizontal 6-Cards-Across Shelf
        self.shelf_scroll = QtWidgets.QScrollArea()
        self.shelf_scroll.setWidgetResizable(True)
        self.shelf_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.shelf_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.shelf_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.shelf_scroll.setStyleSheet(
            "QScrollArea { background: transparent; }"
            "QScrollBar:horizontal { height: 6px; background: rgba(255,255,255,10); border-radius: 3px; }"
            "QScrollBar::handle:horizontal { background: rgba(125,211,252,110); border-radius: 3px; min-width: 40px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }"
        )
        self.shelf_container = QtWidgets.QWidget()
        self.shelf_container.setStyleSheet("background: transparent;")
        self.shelf_layout = QtWidgets.QHBoxLayout(self.shelf_container)
        self.shelf_layout.setContentsMargins(0, 4, 0, 8)
        self.shelf_layout.setSpacing(14)
        self.shelf_layout.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        self.shelf_scroll.setWidget(self.shelf_container)
        cin_lay.addWidget(self.shelf_scroll)

        self.stack.addWidget(self.page_cinema)

        # Page 1: Folders / NAS Browser
        self.page_folders = self._build_folders_page()
        self.stack.addWidget(self.page_folders)

        # Page 2: Settings Page
        self.page_settings = self._build_settings_page()
        self.stack.addWidget(self.page_settings)

        self._style_nav_tabs()

    def _build_folders_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 20, 0, 10)
        lay.setSpacing(16)

        hdr = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("Library Folders & Network Shares")
        title.setStyleSheet("color: #FFFFFF; font-family: 'Segoe UI'; font-size: 26px; font-weight: 800;")
        hdr.addWidget(title)
        hdr.addStretch(1)

        btn_add = QtWidgets.QPushButton("+ Add Folder / NAS")
        btn_add.setCursor(QtCore.Qt.PointingHandCursor)
        btn_add.setFixedHeight(38)
        btn_add.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #0B111C; border-radius: 10px; padding: 0 18px;"
            " font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #BAE6FD; }"
        )
        btn_add.clicked.connect(self._on_add_folder)
        hdr.addWidget(btn_add)

        btn_open = QtWidgets.QPushButton("Browse Single File...")
        btn_open.setCursor(QtCore.Qt.PointingHandCursor)
        btn_open.setFixedHeight(38)
        btn_open.setStyleSheet(
            "QPushButton { background-color: rgba(24, 33, 49, 220); color: #F1F5F9; border: 1px solid rgba(255,255,255,36);"
            " border-radius: 10px; padding: 0 18px; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; }"
            "QPushButton:hover { border-color: #7DD3FC; }"
        )
        btn_open.clicked.connect(self.openFileRequested.emit)
        hdr.addWidget(btn_open)
        lay.addLayout(hdr)

        self.folders_list_layout = QtWidgets.QVBoxLayout()
        self.folders_list_layout.setSpacing(10)
        lay.addLayout(self.folders_list_layout)
        lay.addStretch(1)
        return page

    def _build_settings_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        page.setStyleSheet("background: transparent;")
        outer = QtWidgets.QVBoxLayout(page)
        outer.setContentsMargins(0, 16, 0, 8)
        outer.setSpacing(16)

        title = QtWidgets.QLabel("3D Output & Audio Settings")
        title.setStyleSheet("color: #FFFFFF; font-family: 'Segoe UI'; font-size: 26px; font-weight: 800;")
        outer.addWidget(title)

        # Output Mode Grid Card
        card_fmt = QtWidgets.QFrame()
        card_fmt.setStyleSheet(
            "QFrame { background-color: rgba(15, 22, 34, 220); border: 1px solid rgba(255,255,255,24); border-radius: 14px; }"
        )
        fmt_lay = QtWidgets.QVBoxLayout(card_fmt)
        fmt_lay.setContentsMargins(20, 16, 20, 16)
        fmt_lay.setSpacing(12)

        lbl_fmt = QtWidgets.QLabel("3D Output Format (Applies to MVC Video & 3D UI Projection)")
        lbl_fmt.setStyleSheet("color: #7DD3FC; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; border: none; background: transparent;")
        fmt_lay.addWidget(lbl_fmt)

        grid = QtWidgets.QGridLayout()
        grid.setSpacing(10)
        self.mode_buttons = {}
        for idx, (mode_id, name, desc, stereo_tag) in enumerate(OUTPUT_MODES):
            btn = QtWidgets.QPushButton(f"{name}\n{desc}")
            btn.setCursor(QtCore.Qt.PointingHandCursor)
            btn.setFixedHeight(58)
            btn.clicked.connect(lambda _=False, m=mode_id: self._select_output_mode(m))
            grid.addWidget(btn, idx // 3, idx % 3)
            self.mode_buttons[mode_id] = btn
        fmt_lay.addLayout(grid)
        outer.addWidget(card_fmt)

        # Toggles Card
        card_tog = QtWidgets.QFrame()
        card_tog.setStyleSheet(
            "QFrame { background-color: rgba(15, 22, 34, 220); border: 1px solid rgba(255,255,255,24); border-radius: 14px; }"
        )
        tog_lay = QtWidgets.QHBoxLayout(card_tog)
        tog_lay.setContentsMargins(20, 16, 20, 16)
        tog_lay.setSpacing(14)

        self.chk_passthrough = QtWidgets.QCheckBox("WASAPI Bitstream Passthrough (Dolby Atmos / TrueHD / DTS-HD MA)")
        self.chk_passthrough.setChecked(self.config.passthrough)
        self.chk_passthrough.setStyleSheet(
            "QCheckBox { color: #F1F5F9; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; spacing: 10px; background: transparent; border: none; }"
        )
        self.chk_passthrough.toggled.connect(self._on_passthrough_toggled)
        tog_lay.addWidget(self.chk_passthrough)

        self.chk_swap_eyes = QtWidgets.QCheckBox("Swap Left / Right Eyes")
        self.chk_swap_eyes.setChecked(self.config.swap_eyes)
        self.chk_swap_eyes.setStyleSheet(self.chk_passthrough.styleSheet())
        self.chk_swap_eyes.toggled.connect(self._on_swap_toggled)
        tog_lay.addWidget(self.chk_swap_eyes)

        self.chk_fullscreen = QtWidgets.QCheckBox("Fullscreen on Play")
        self.chk_fullscreen.setChecked(bool(self.config.data.get("fullscreen_on_play", True)))
        self.chk_fullscreen.setStyleSheet(self.chk_passthrough.styleSheet())
        self.chk_fullscreen.toggled.connect(self._on_fullscreen_toggled)
        tog_lay.addWidget(self.chk_fullscreen)

        self.chk_bd_menu = QtWidgets.QCheckBox("3D BD ISO: Full Disc Menu (BD-J / HDMV)")
        self.chk_bd_menu.setChecked(self.config.bd_iso_menu)
        self.chk_bd_menu.setStyleSheet(self.chk_passthrough.styleSheet())
        self.chk_bd_menu.toggled.connect(self._on_bd_menu_toggled)
        tog_lay.addWidget(self.chk_bd_menu)

        tog_lay.addStretch(1)
        outer.addWidget(card_tog)

        # Subtitles Size Card (SUP / 3D Live Scale)
        card_sub = QtWidgets.QFrame()
        card_sub.setStyleSheet(
            "QFrame { background-color: rgba(15, 22, 34, 220); border: 1px solid rgba(255,255,255,24); border-radius: 14px; }"
        )
        sub_lay = QtWidgets.QHBoxLayout(card_sub)
        sub_lay.setContentsMargins(20, 14, 20, 14)
        sub_lay.setSpacing(10)

        lbl_sub_title = QtWidgets.QLabel("Subtitles Size (SUP / 3D Scale)")
        lbl_sub_title.setStyleSheet("color: #F1F5F9; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700; background: transparent; border: none;")
        sub_lay.addWidget(lbl_sub_title)

        lbl_sub_desc = QtWidgets.QLabel("Live resize for Blu-ray SUP/PGS & text subtitles (also in Playback Quick Settings)")
        lbl_sub_desc.setStyleSheet("color: #94A3B8; font-family: 'Segoe UI'; font-size: 12px; background: transparent; border: none;")
        sub_lay.addWidget(lbl_sub_desc)
        sub_lay.addStretch(1)

        btn_sub_style = (
            "QPushButton { background-color: rgba(24, 34, 50, 220); color: #E2E8F0; border: 1px solid rgba(255,255,255,28);"
            " border-radius: 8px; padding: 6px 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
        )
        btn_sub_minus = QtWidgets.QPushButton("−10%")
        btn_sub_minus.setCursor(QtCore.Qt.PointingHandCursor)
        btn_sub_minus.setStyleSheet(btn_sub_style)
        btn_sub_minus.clicked.connect(lambda: self._adjust_sub_scale(-10))
        sub_lay.addWidget(btn_sub_minus)

        self.btn_sub_scale_val = QtWidgets.QPushButton(f"{self.config.sub_scale}%")
        self.btn_sub_scale_val.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_sub_scale_val.setStyleSheet(
            "QPushButton { background-color: rgba(14, 62, 92, 235); color: #E0F2FE; border: 1.5px solid #38BDF8;"
            " border-radius: 8px; padding: 6px 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
        )
        self.btn_sub_scale_val.clicked.connect(lambda: self._set_sub_scale(100))
        sub_lay.addWidget(self.btn_sub_scale_val)

        btn_sub_plus = QtWidgets.QPushButton("+10%")
        btn_sub_plus.setCursor(QtCore.Qt.PointingHandCursor)
        btn_sub_plus.setStyleSheet(btn_sub_style)
        btn_sub_plus.clicked.connect(lambda: self._adjust_sub_scale(10))
        sub_lay.addWidget(btn_sub_plus)

        outer.addWidget(card_sub)

        # Info note
        info = QtWidgets.QLabel(
            "Auto-3D UI: Launches in 2D UI. Playing an MVC 3D movie automatically activates 3D UI matching your chosen output format "
            "(TAB, SBS, or HDMI 1.4a 1920×2205 Frame Packing) and keeps it active across the menu until a 2D movie plays or you toggle 3D UI off."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #94A3B8; font-family: 'Segoe UI'; font-size: 12px;")
        outer.addWidget(info)

        outer.addStretch(1)
        self._refresh_mode_buttons()
        return page

    # ── STYLING & STATE SYNC ────────────────────────────────────────────────

    def _style_nav_tabs(self):
        for key, btn in self.nav_buttons.items():
            if key == self.active_tab:
                btn.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; color: #090D16; border: none; border-radius: 16px;"
                    " padding: 0 18px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background: transparent; color: #CBD5E1; border: none; border-radius: 16px;"
                    " padding: 0 18px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }"
                    "QPushButton:hover { color: #FFFFFF; background-color: rgba(255,255,255,16); }"
                )

    def _sync_3d_pill(self, mode: str):
        label = self.stereo_ctrl.badge_label()
        self.btn_3d_toggle.setText(f"  {label}  ")
        if mode != "OFF":
            self.btn_3d_toggle.setStyleSheet(
                "QPushButton { background-color: rgba(12, 54, 78, 235); color: #E0F2FE; border: 1.5px solid #38BDF8;"
                " border-radius: 19px; padding: 0 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 800; }"
                "QPushButton:hover { background-color: rgba(16, 72, 102, 245); }"
            )
        else:
            self.btn_3d_toggle.setStyleSheet(
                "QPushButton { background-color: rgba(16, 24, 38, 215); color: #CBD5E1; border: 1px solid rgba(255,255,255,36);"
                " border-radius: 19px; padding: 0 16px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; }"
                "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
            )

    def _refresh_mode_buttons(self):
        cur = self.config.output_mode
        for m, btn in self.mode_buttons.items():
            if m == cur:
                btn.setStyleSheet(
                    "QPushButton { background-color: rgba(14, 62, 92, 235); color: #FFFFFF; border: 2px solid #38BDF8;"
                    " border-radius: 10px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700; padding: 6px; }"
                )
            else:
                btn.setStyleSheet(
                    "QPushButton { background-color: rgba(22, 30, 46, 210); color: #CBD5E1; border: 1px solid rgba(255,255,255,24);"
                    " border-radius: 10px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; padding: 6px; }"
                    "QPushButton:hover { border-color: #7DD3FC; color: #FFFFFF; }"
                )

    def _select_output_mode(self, mode_id: int):
        self.stereo_ctrl.update_preferred_output_mode(mode_id)
        self._refresh_mode_buttons()
        self._sync_3d_pill(self.stereo_ctrl.mode)

    def _on_toggle_3d_clicked(self):
        self.stereo_ctrl.toggle_manual()

    def _on_passthrough_toggled(self, checked: bool):
        self.config.passthrough = checked
        self.passthroughChanged.emit(checked)

    def _on_swap_toggled(self, checked: bool):
        self.config.swap_eyes = checked

    def _on_fullscreen_toggled(self, checked: bool):
        self.config.data["fullscreen_on_play"] = checked
        self.config.save()

    def _on_bd_menu_toggled(self, checked: bool):
        self.config.bd_iso_menu = checked
        if self.items and 0 <= self.selected_idx < len(self.items):
            self._update_hero(self.items[self.selected_idx])

    def _adjust_sub_scale(self, delta: int):
        self._set_sub_scale(self.config.sub_scale + delta)

    def _set_sub_scale(self, scale_pct: int):
        self.config.sub_scale = scale_pct
        self.btn_sub_scale_val.setText(f"{self.config.sub_scale}%")
        self.subScaleChanged.emit(self.config.sub_scale)

    # ── TAB NAVIGATION & LIBRARY LOADING ────────────────────────────────────

    def switch_tab(self, key: str):
        self.active_tab = key
        self._style_nav_tabs()
        if key == "library":
            self.active_folder_filter = None
            self.stack.setCurrentWidget(self.page_cinema)
            self.refresh_library()
        elif key == "history":
            self.active_folder_filter = None
            self.stack.setCurrentWidget(self.page_cinema)
            self.refresh_library(history_only=True)
        elif key == "folders":
            self.stack.setCurrentWidget(self.page_folders)
            self._rebuild_folders_list()
        elif key == "settings":
            self._refresh_mode_buttons()
            self.chk_passthrough.setChecked(self.config.passthrough)
            self.chk_swap_eyes.setChecked(self.config.swap_eyes)
            self.chk_bd_menu.setChecked(self.config.bd_iso_menu)
            self.btn_sub_scale_val.setText(f"{self.config.sub_scale}%")
            self.stack.setCurrentWidget(self.page_settings)

    def _rebuild_folders_list(self):
        while self.folders_list_layout.count():
            child = self.folders_list_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        folders = self.config.library_folders
        if not folders:
            empty = QtWidgets.QLabel("No library folders configured yet. Click '+ Add Folder / NAS' to add one.")
            empty.setStyleSheet("color: #94A3B8; font-family: 'Segoe UI'; font-size: 14px;")
            self.folders_list_layout.addWidget(empty)
            return

        for f in folders:
            row = QtWidgets.QFrame()
            row.setStyleSheet(
                "QFrame { background-color: rgba(15, 22, 34, 220); border: 1px solid rgba(255,255,255,26); border-radius: 12px; }"
            )
            rl = QtWidgets.QHBoxLayout(row)
            rl.setContentsMargins(18, 12, 18, 12)
            lbl = QtWidgets.QLabel(f)
            lbl.setStyleSheet("color: #F8FAFC; font-family: 'Segoe UI'; font-size: 14px; font-weight: 600; border: none; background: transparent;")
            rl.addWidget(lbl, 1)

            btn_browse = QtWidgets.QPushButton("Open in Wall")
            btn_browse.setCursor(QtCore.Qt.PointingHandCursor)
            btn_browse.setStyleSheet(
                "QPushButton { background-color: rgba(56, 189, 248, 45); color: #7DD3FC; border: 1px solid #38BDF8;"
                " border-radius: 8px; padding: 6px 14px; font-weight: 700; }"
                "QPushButton:hover { background-color: rgba(56, 189, 248, 85); color: #FFFFFF; }"
            )
            btn_browse.clicked.connect(lambda _=False, folder=f: self._open_folder_in_wall(folder))
            rl.addWidget(btn_browse)

            btn_rem = QtWidgets.QPushButton("Remove")
            btn_rem.setCursor(QtCore.Qt.PointingHandCursor)
            btn_rem.setStyleSheet(
                "QPushButton { background-color: rgba(239, 68, 68, 35); color: #FCA5A5; border: 1px solid rgba(239,68,68,90);"
                " border-radius: 8px; padding: 6px 14px; font-weight: 600; }"
                "QPushButton:hover { background-color: rgba(239, 68, 68, 70); color: #FFFFFF; }"
            )
            btn_rem.clicked.connect(lambda _=False, folder=f: self._remove_folder(folder))
            rl.addWidget(btn_rem)
            self.folders_list_layout.addWidget(row)

    def _open_folder_in_wall(self, folder: str):
        self.active_tab = "library"
        self.active_folder_filter = folder
        self._style_nav_tabs()
        self.stack.setCurrentWidget(self.page_cinema)
        self.refresh_library()

    def _on_add_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Movie Folder or Network Share")
        if d:
            self.config.add_folder(d)
            self._rebuild_folders_list()

    def _remove_folder(self, folder: str):
        self.config.remove_folder(folder)
        self._rebuild_folders_list()

    def refresh_library(self, history_only: bool = False):
        if self._worker and self._worker.isRunning():
            self._worker.stop()
            self._worker.wait(500)

        if history_only:
            self.items = self.config.get_history_items()
            self.lbl_shelf_title.setText("Recently Watched")
            self.lbl_shelf_meta.setText(f"{len(self.items)} Titles")
        elif self.active_folder_filter:
            self.items = self.config.scan_folder(self.active_folder_filter)
            self.lbl_shelf_title.setText(os.path.basename(self.active_folder_filter) or self.active_folder_filter)
            self.lbl_shelf_meta.setText(f"{self.active_folder_filter} · {len(self.items)} Titles")
        else:
            self.items = self.config.scan_all_library()
            self.lbl_shelf_title.setText("3D Movies")
            first_folder = self.config.library_folders[0] if self.config.library_folders else "Local Library"
            self.lbl_shelf_meta.setText(f"{first_folder} · {len(self.items)} Titles")

        self._rebuild_cards()
        if self.items:
            self.select_card(min(self.selected_idx, len(self.items) - 1))
            self._worker = _ProbeWorker(self.config, self.items, self)
            self._worker.itemReady.connect(self._on_item_probed)
            self._worker.start()
        else:
            self._render_empty_hero()

    def _rebuild_cards(self):
        self.cards.clear()
        while self.shelf_layout.count():
            ch = self.shelf_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()

        for idx, item in enumerate(self.items):
            card = MovieCardWidget(idx, item, self.shelf_container)
            card.selected.connect(self.select_card)
            card.activated.connect(self._activate_card)
            self.shelf_layout.addWidget(card)
            self.cards.append(card)
        self._update_card_sizes()

    def _update_card_sizes(self):
        # Exact 6-cards-across proportion matching the approved Obsidian Cinema Wall
        usable_w = max(960, self.width() - 72)
        gap = 14
        card_w = max(152, int((usable_w - 5 * gap) / 6))
        thumb_h = int(round(card_w * 9.0 / 16.0))
        card_h = thumb_h + 56
        for c in self.cards:
            c.setFixedSize(card_w, card_h)
        self.shelf_scroll.setFixedHeight(card_h + 20)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_card_sizes()

    def _on_item_probed(self, updated: MediaItem):
        for idx, it in enumerate(self.items):
            if it.path == updated.path:
                self.items[idx] = updated
                if idx < len(self.cards):
                    self.cards[idx].update_item(updated)
                if idx == self.selected_idx:
                    self._update_hero(updated)
                break

    def select_card(self, idx: int):
        if not self.items:
            return
        idx = max(0, min(len(self.items) - 1, idx))
        self.selected_idx = idx
        for i, c in enumerate(self.cards):
            c.set_selected(i == idx)
        if idx < len(self.cards):
            self.shelf_scroll.ensureWidgetVisible(self.cards[idx], 40, 10)
        self._update_hero(self.items[idx])

    def _activate_card(self, idx: int):
        if 0 <= idx < len(self.items):
            it = self.items[idx]
            use_menu = bool(it.path.lower().endswith(".iso") and self.config.bd_iso_menu)
            self.playRequested.emit(it.path, it.is_mvc_3d, 0, use_menu)

    def _render_empty_hero(self):
        self._backdrop_pm = None
        self.lbl_kicker.setText("VLC4MVC CINEMA · READY")
        self.lbl_hero_title.setText("Add a 3D Movie Folder or Open a File")
        self.lbl_hero_desc.setText("Click 'Open File' or switch to 'Folders / NAS' to browse your 3D Blu-ray MVC MKVs or ISOs.")
        self._set_badges([])
        self.btn_play_3d.setText("Open Movie File...")
        self.btn_play_alt_iso.hide()
        self.btn_play_2d.hide()
        self.btn_resume.hide()
        self.btn_chapters_info.hide()
        self.update()

    def _set_badges(self, badges):
        while self.badges_layout.count():
            ch = self.badges_layout.takeAt(0)
            if ch.widget():
                ch.widget().deleteLater()
        for text, bg, fg, border in badges:
            lbl = QtWidgets.QLabel(text)
            lbl.setStyleSheet(
                f"background-color: {bg}; color: {fg}; border: 1px solid {border}; border-radius: 6px;"
                " padding: 4px 10px; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700;"
            )
            self.badges_layout.addWidget(lbl)

    def _update_hero(self, item: MediaItem):
        kicker_folder = item.folder_label.upper() if item.folder_label else "LIBRARY"
        kicker_tail = "READY FOR BITSTREAM" if self.config.passthrough else "DIRECT AUDIO"
        self.lbl_kicker.setText(f"{kicker_folder}  ·  {kicker_tail}")
        self.lbl_hero_title.setText(item.title)

        badges = []
        if item.is_audio:
            badges.append(("AUDIO", "rgba(76, 29, 149, 215)", "#DDD6FE", "rgba(167, 139, 250, 165)"))
        elif item.is_mvc_3d:
            badges.append(("H.264 MVC 3D", "rgba(12, 62, 88, 220)", "#7DD3FC", "rgba(56, 189, 248, 170)"))
        else:
            badges.append(("2D VIDEO", "rgba(30, 41, 59, 210)", "#CBD5E1", "rgba(148, 163, 184, 110)"))

        if item.audio_badge:
            if item.audio_badge == "ATMOS":
                badges.append(("DOLBY ATMOS", "rgba(92, 64, 16, 220)", "#FCD34D", "rgba(245, 158, 11, 175)"))
            else:
                badges.append((item.audio_badge, "rgba(30, 41, 59, 220)", "#E2E8F0", "rgba(148, 163, 184, 130)"))
        if item.resolution:
            badges.append((item.resolution.upper(), "rgba(22, 30, 46, 215)", "#E2E8F0", "rgba(255,255,255,34)"))
        if item.duration_ms > 0:
            mins = item.duration_ms // 60000
            h_p, m_p = divmod(mins, 60)
            dur_str = f"{h_p}H {m_p:02d}M" if h_p else f"{m_p}M"
            if item.chapters_count > 0:
                dur_str += f" · {item.chapters_count} CHAPTERS"
            badges.append((dur_str, "rgba(22, 30, 46, 215)", "#E2E8F0", "rgba(255,255,255,34)"))
        if item.size_bytes > 0:
            badges.append((format_size(item.size_bytes), "rgba(22, 30, 46, 215)", "#CBD5E1", "rgba(255,255,255,28)"))
        self._set_badges(badges)

        is_iso = item.path.lower().endswith(".iso")
        if item.is_audio:
            desc = "Lossless / high-fidelity audio playback with full folder queue and real-time 60fps FFT dynamic visualizer."
            self.btn_play_3d.setText("▶   Play Audio")
            self.btn_play_alt_iso.hide()
            self.btn_play_2d.hide()
        elif item.is_mvc_3d:
            desc = "Full-resolution stereoscopic MVC 3D playback via native edge264-mvc decoder."
            if is_iso:
                desc = "Decrypted 3D Blu-ray ISO — boot from the interactive BD-J/HDMV Disc Menu or jump straight into the 3D main feature."
            if item.audio_summary:
                desc += f" Primary audio: {item.audio_summary}."
            if is_iso:
                if self.config.bd_iso_menu:
                    self.btn_play_3d.setText("▶   Play Disc Menu (3D)")
                    self.btn_play_alt_iso.setText("▶   Direct Feature (3D)")
                else:
                    self.btn_play_3d.setText("▶   Direct Feature (3D)")
                    self.btn_play_alt_iso.setText("▶   Play Disc Menu (3D)")
                self.btn_play_alt_iso.show()
            else:
                self.btn_play_3d.setText("▶   Play in 3D")
                self.btn_play_alt_iso.hide()
            self.btn_play_2d.show()
        else:
            desc = f"Standard 2D playback ({item.audio_summary or 'Direct audio'}). Automatically switches interface to 2D."
            self.btn_play_3d.setText("▶   Play Disc Menu" if is_iso else "▶   Play Movie")
            self.btn_play_alt_iso.hide()
            self.btn_play_2d.hide()
        self.lbl_hero_desc.setText(desc)

        if item.resume_ms > 5000:
            self.btn_resume.setText(f"Resume · {format_ms(item.resume_ms)}")
            self.btn_resume.show()
        else:
            self.btn_resume.hide()

        if item.chapters_count > 0:
            self.btn_chapters_info.setText(f"Chapters ({item.chapters_count})")
            self.btn_chapters_info.show()
        else:
            self.btn_chapters_info.hide()

        if item.thumb_path and os.path.isfile(item.thumb_path):
            pm = QtGui.QPixmap(item.thumb_path)
            self._backdrop_pm = pm if not pm.isNull() else None
        else:
            self._backdrop_pm = None
        self.update()

    def _on_play_primary(self):
        if not self.items:
            self.openFileRequested.emit()
            return
        it = self.items[self.selected_idx]
        use_menu = bool(it.path.lower().endswith(".iso") and self.config.bd_iso_menu)
        self.playRequested.emit(it.path, it.is_mvc_3d, 0, use_menu)

    def _on_play_alt_iso(self):
        if not self.items:
            return
        it = self.items[self.selected_idx]
        use_menu = not self.config.bd_iso_menu
        self.playRequested.emit(it.path, it.is_mvc_3d, 0, use_menu)

    def _on_play_2d(self):
        if not self.items:
            return
        it = self.items[self.selected_idx]
        self.playRequested.emit(it.path, False, 0, False)

    def _on_resume(self):
        if not self.items:
            return
        it = self.items[self.selected_idx]
        self.playRequested.emit(it.path, it.is_mvc_3d, it.resume_ms, False)

    # ── KEYBOARD NAVIGATION ─────────────────────────────────────────────────

    def keyPressEvent(self, event: QtGui.QKeyEvent):
        if self.stack.currentWidget() is self.page_cinema and self.items:
            k = event.key()
            if k == QtCore.Qt.Key_Right:
                self.select_card(self.selected_idx + 1)
                return
            if k == QtCore.Qt.Key_Left:
                self.select_card(self.selected_idx - 1)
                return
            if k in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self._on_play_primary()
                return
        super().keyPressEvent(event)

    # ── OBSIDIAN CINEMA BACKDROP PAINT ──────────────────────────────────────

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        w, h = self.width(), self.height()

        # Deep Obsidian base
        p.fillRect(self.rect(), QtGui.QColor("#070A10"))

        if self._backdrop_pm is not None and self.stack.currentWidget() is self.page_cinema:
            scaled = self._backdrop_pm.scaled(
                w, h,
                QtCore.Qt.KeepAspectRatioByExpanding,
                QtCore.Qt.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - w) // 2)
            sy = max(0, (scaled.height() - h) // 2)
            p.setOpacity(0.55)
            p.drawPixmap(QtCore.QRect(0, 0, w, h), scaled, QtCore.QRect(sx, sy, w, h))
            p.setOpacity(1.0)

        # Left-to-right obsidian spotlight vignette so hero text is razor sharp
        h_grad = QtGui.QLinearGradient(0, 0, w, 0)
        h_grad.setColorAt(0.0, QtGui.QColor(7, 10, 16, 250))
        h_grad.setColorAt(0.42, QtGui.QColor(7, 10, 16, 215))
        h_grad.setColorAt(0.75, QtGui.QColor(7, 10, 16, 95))
        h_grad.setColorAt(1.0, QtGui.QColor(7, 10, 16, 150))
        p.fillRect(self.rect(), h_grad)

        # Top & bottom cinema framing vignette
        v_grad = QtGui.QLinearGradient(0, 0, 0, h)
        v_grad.setColorAt(0.0, QtGui.QColor(7, 10, 16, 210))
        v_grad.setColorAt(0.18, QtGui.QColor(7, 10, 16, 40))
        v_grad.setColorAt(0.60, QtGui.QColor(7, 10, 16, 145))
        v_grad.setColorAt(0.82, QtGui.QColor(7, 10, 16, 245))
        v_grad.setColorAt(1.0, QtGui.QColor(7, 10, 16, 255))
        p.fillRect(self.rect(), v_grad)

        p.end()
