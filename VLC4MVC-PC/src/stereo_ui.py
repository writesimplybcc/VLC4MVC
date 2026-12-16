"""
Full-App Stereoscopic 3D UI Controller & Native-4K Sharp Stereo Container for Windows (PySide6).

State Machine (identical to VLC4MVC Android TV):
- Starts in 2D UI ("OFF") on app launch.
- Auto-switches to 3D UI ("TAB", "SBS", or "FP" 1920x2205 Frame Packing) as soon as an MVC 3D
  stream plays (VLC4MVC_ACTIVE == "1").
- Stays in 3D UI when returning to the Home menu between 3D movies so the projector stays locked.
- Automatically reverts to 2D UI when a 2D stream plays (or when manually toggled OFF).

Rendering:
- In 2D ("OFF") mode, the content widget lives directly inside StereoViewport for zero-overhead
  native rendering.
- In 3D ("TAB" / "SBS" / "FP") mode, the content widget is detached into a hidden offscreen host
  (WA_DontShowOnScreen) so it NEVER paints raw 2D over the stereo canvas, while StereoViewport
  renders it into a crisp native-DPI pixmap and projects both eyes with SmoothPixmapTransform
  (including the exact 45-line black active blanking gap for HDMI 1.4a 1920x2205 Frame Packing).
"""
from PySide6 import QtCore, QtGui, QtWidgets
from libvlc_backend import output_mode_to_stereo


class StereoUiController(QtCore.QObject):
    modeChanged = QtCore.Signal(str)  # "OFF", "TAB", "SBS", "FP"

    def __init__(self, config):
        super().__init__()
        self.config = config
        self._mode = "OFF"
        self.force_2d_next = False

    @property
    def mode(self) -> str:
        return self._mode

    def preferred_format(self) -> str:
        fmt = output_mode_to_stereo(self.config.output_mode)
        return fmt if fmt != "OFF" else "TAB"

    def set_mode(self, new_mode: str):
        if new_mode not in ("OFF", "TAB", "SBS", "FP"):
            new_mode = "OFF"
        if self._mode != new_mode:
            self._mode = new_mode
            self.modeChanged.emit(new_mode)

    def on_stream_detected(self, is_mvc_3d: bool, native_output_mode: int = -1):
        # Main-page 3D UI toggle is strictly user-controlled:
        # - Toggle ON:  UI stays in 3D (TAB/SBS/FP), 3D movies play 3D, 2D movies play 2D.
        # - Toggle OFF: UI stays in 2D, 3D movies play 3D in user's format, 2D movies play 2D.
        # Only update the active 3D UI projection format if the user already has 3D UI turned ON.
        if self._mode != "OFF" and is_mvc_3d and native_output_mode >= 0:
            fmt = output_mode_to_stereo(native_output_mode)
            if fmt != "OFF":
                self.set_mode(fmt)

    def toggle_manual(self) -> str:
        if self._mode == "OFF":
            self.set_mode(self.preferred_format())
        else:
            self.set_mode("OFF")
        return self._mode

    def update_preferred_output_mode(self, output_mode_id: int):
        self.config.output_mode = output_mode_id
        mapped = output_mode_to_stereo(output_mode_id)
        if mapped == "OFF":
            self.set_mode("OFF")
        elif self._mode != "OFF":
            self.set_mode(mapped)

    def badge_label(self) -> str:
        pref = self.preferred_format()
        if self._mode == "OFF":
            return f"3D UI: OFF ({pref})"
        return f"3D UI: ON · {self._mode}"


class StereoViewport(QtWidgets.QWidget):
    """
    Wraps any full-screen QWidget (Home UI, Settings, or Transparent Playback Overlay)
    and renders it in 2D, TAB, SBS, or HDMI 1.4a 1920x2205 Frame Packing (45-line gap)
    with full mouse & wheel coordinate un-mapping and keyboard forwarding.
    """

    def __init__(self, stereo_ctrl: StereoUiController, opaque_bg: bool = True, parent=None):
        super().__init__(parent)
        self.stereo_ctrl = stereo_ctrl
        self.opaque_bg = opaque_bg
        self._content: QtWidgets.QWidget | None = None
        self._stereo_mode = stereo_ctrl.mode
        self._rendering = False

        self.setMouseTracking(True)
        if not opaque_bg:
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)

        self.stereo_ctrl.modeChanged.connect(self._on_mode_changed)

        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setInterval(33)
        self._refresh_timer.timeout.connect(self._tick_stereo_refresh)

    def set_content_widget(self, widget: QtWidgets.QWidget):
        if self._content is not None:
            self._content.setParent(None)
        self._content = widget
        self._sync_child_visibility()

    def _on_mode_changed(self, new_mode: str):
        self._stereo_mode = new_mode
        self._sync_child_visibility()
        self.update()

    def _sync_child_visibility(self):
        if self._content is None:
            return
        if self._stereo_mode == "OFF":
            self._refresh_timer.stop()
            self._content.setAttribute(QtCore.Qt.WA_DontShowOnScreen, False)
            if self._content.parentWidget() is not self:
                self._content.setParent(self)
            self._content.setGeometry(self.rect())
            self._content.show()
        else:
            # Detach into a frameless offscreen surface so it NEVER paints raw 2D over our stereo view,
            # while remaining laid out at full resolution for crisp pixmap rendering and event dispatch.
            self._content.setParent(None, QtCore.Qt.FramelessWindowHint)
            self._content.setAttribute(QtCore.Qt.WA_DontShowOnScreen, True)
            if not self.opaque_bg:
                self._content.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self._content.resize(self.size())
            self._content.show()
            self._refresh_timer.start()

    def _tick_stereo_refresh(self):
        if self._stereo_mode != "OFF" and self.isVisible():
            self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._content is not None:
            if self._stereo_mode == "OFF":
                self._content.setGeometry(self.rect())
            else:
                self._content.resize(self.size())
        self.update()

    def closeEvent(self, event):
        if self._content is not None and self._content.parentWidget() is None:
            self._content.close()
        super().closeEvent(event)

    def paintEvent(self, event):
        if self._stereo_mode == "OFF" or self._content is None or self._rendering:
            return

        w = self.width()
        h = self.height()
        if w <= 0 or h <= 0:
            return

        self._rendering = True
        try:
            if self._content.size() != self.size():
                self._content.resize(self.size())
            dpr = self.devicePixelRatioF()
            # Render the logical UI once into a crisp native-DPI pixmap, then draw both eyes
            # with SmoothPixmapTransform! At 4K (3840x2160), each eye gets full 1080p sharpness.
            pm = QtGui.QPixmap(int(round(w * dpr)), int(round(h * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(QtGui.QColor("#070A10") if self.opaque_bg else QtCore.Qt.transparent)
            self._content.render(
                pm,
                QtCore.QPoint(0, 0),
                QtGui.QRegion(),
                QtWidgets.QWidget.DrawChildren | QtWidgets.QWidget.DrawWindowBackground,
            )

            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)

            if self.opaque_bg:
                painter.fillRect(self.rect(), QtCore.Qt.black)
            else:
                painter.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)

            src = QtCore.QRectF(0, 0, pm.width(), pm.height())
            if self._stereo_mode == "TAB":
                half_h = h / 2.0
                painter.drawPixmap(QtCore.QRectF(0, 0, w, half_h), pm, src)
                painter.drawPixmap(QtCore.QRectF(0, half_h, w, half_h), pm, src)
            elif self._stereo_mode == "SBS":
                half_w = w / 2.0
                painter.drawPixmap(QtCore.QRectF(0, 0, half_w, h), pm, src)
                painter.drawPixmap(QtCore.QRectF(half_w, 0, half_w, h), pm, src)
            elif self._stereo_mode == "FP":
                # HDMI 1.4a 1920x2205 Frame Packing: Top (1080/2205), Black Gap (45/2205), Bottom (1080/2205)
                eye_h = h * (1080.0 / 2205.0)
                gap_h = h * (45.0 / 2205.0)
                painter.drawPixmap(QtCore.QRectF(0, 0, w, eye_h), pm, src)
                painter.fillRect(QtCore.QRectF(0, eye_h, w, gap_h), QtCore.Qt.black)
                painter.drawPixmap(QtCore.QRectF(0, eye_h + gap_h, w, eye_h), pm, src)

            painter.end()
        finally:
            self._rendering = False

    def _map_stereo_point(self, pt: QtCore.QPointF) -> QtCore.QPointF:
        w, h = float(self.width()), float(self.height())
        if w <= 0 or h <= 0 or self._stereo_mode == "OFF":
            return pt
        x, y = pt.x(), pt.y()
        if self._stereo_mode == "TAB":
            half_h = h * 0.5
            ly = (y if y < half_h else y - half_h) * 2.0
            return QtCore.QPointF(x, max(0.0, min(h - 1.0, ly)))
        if self._stereo_mode == "SBS":
            half_w = w * 0.5
            lx = (x if x < half_w else x - half_w) * 2.0
            return QtCore.QPointF(max(0.0, min(w - 1.0, lx)), y)
        if self._stereo_mode == "FP":
            eye_h = h * (1080.0 / 2205.0)
            gap_h = h * (45.0 / 2205.0)
            if y < eye_h:
                ly = (y / eye_h) * h
            elif y >= eye_h + gap_h:
                ly = ((y - eye_h - gap_h) / eye_h) * h
            else:
                ly = h - 1.0
            return QtCore.QPointF(x, max(0.0, min(h - 1.0, ly)))
        return pt

    def _forward_mouse(self, event: QtGui.QMouseEvent):
        if self._stereo_mode == "OFF" or self._content is None:
            return False
        mapped = self._map_stereo_point(event.position())
        pt_int = mapped.toPoint()
        target = self._content.childAt(pt_int) or self._content
        local_pt = target.mapFrom(self._content, pt_int)
        ev = QtGui.QMouseEvent(
            event.type(),
            QtCore.QPointF(local_pt),
            event.globalPosition(),
            event.button(),
            event.buttons(),
            event.modifiers(),
        )
        QtWidgets.QApplication.sendEvent(target, ev)
        self.update()
        return True

    def mousePressEvent(self, event):
        if not self._forward_mouse(event):
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if not self._forward_mouse(event):
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self._forward_mouse(event):
            super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if not self._forward_mouse(event):
            super().mouseMoveEvent(event)

    def wheelEvent(self, event: QtGui.QWheelEvent):
        if self._stereo_mode == "OFF" or self._content is None:
            super().wheelEvent(event)
            return
        mapped = self._map_stereo_point(event.position())
        pt_int = mapped.toPoint()
        target = self._content.childAt(pt_int) or self._content
        local_pt = target.mapFrom(self._content, pt_int)
        ev = QtGui.QWheelEvent(
            QtCore.QPointF(local_pt),
            event.globalPosition(),
            event.pixelDelta(),
            event.angleDelta(),
            event.buttons(),
            event.modifiers(),
            event.phase(),
            event.inverted(),
        )
        QtWidgets.QApplication.sendEvent(target, ev)
        self.update()
