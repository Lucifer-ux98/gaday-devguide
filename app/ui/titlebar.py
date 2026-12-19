"""The top of the window. Since 0.20 the chat panel fills the window edge to edge and there is no title strip: the top
``TITLEBAR_H`` px are the caption area (with the Windows 11 edge-to-edge frame, ``win_frame.py``, empty parts of it drag
the window), the sidebar toggle floats at the top left and the caption buttons (minimise / maximise with Snap Layouts /
close) at the top right. With the standard Windows title bar the toggle is all that is left here."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QWidget

from . import theme
from .widgets import button, label

TITLEBAR_H = 40          # device-independent pixels; the frame code scales it with the DPI


class TitleBar(QWidget):
    """Since 0.20 there is no title strip: the chat runs to the very top of the window and scrolls under this small
    floating control, which holds only the sidebar toggle. The top ``TITLEBAR_H`` px of the window are still the caption
    area (drag to move, double-click to maximise); the caption buttons float on the right."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("titlebar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.toggle = button("‹", "caption", tip="Hide or show the sidebar (Ctrl+B)")
        self.toggle.setFixedSize(30, 30)
        lay.addWidget(self.toggle)
        self.setFixedSize(30, 30)
        self.reserve_width = 0

    def set_caption_reserve(self, width: int) -> None:
        self.reserve_width = max(0, int(width))       # the caption buttons' width (kept for the frame's hit testing)

    def interactive_widgets(self) -> list[QWidget]:
        """Widgets that must stay clickable inside the caption area (everything else there drags the window)."""
        return [self.toggle]


class CaptionButtons(QWidget):
    """Minimise / maximise-restore / close in the top-right corner, drawn like Windows 11's (46 x 36 each). With the
    edge-to-edge frame Windows reports this area as the real caption buttons (HTMINBUTTON / HTMAXBUTTON / HTCLOSE), so
    Snap Layouts opens over maximise; hover and press states then come from the frame (``set_state``). Plain mouse clicks
    work too (used when the frame code is not handling the area)."""

    BTN_W, BTN_H = 46, 36
    clicked = Signal(str)                               # "min" | "max" | "close"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.BTN_W * 3, self.BTN_H)
        self.hover: str | None = None
        self.pressed: str | None = None
        self.maximized = False
        self.active_window = True
        self.setMouseTracking(True)
        self.setToolTip("")

    NAMES = ("min", "max", "close")

    def button_rect(self, name: str) -> QRectF:
        i = self.NAMES.index(name)
        return QRectF(i * self.BTN_W, 0, self.BTN_W, self.BTN_H)

    def name_at(self, x: float) -> str | None:
        i = int(x // self.BTN_W)
        return self.NAMES[i] if 0 <= i < 3 else None

    def set_state(self, hover: str | None, pressed: str | None) -> None:
        if (hover, pressed) != (self.hover, self.pressed):
            self.hover, self.pressed = hover, pressed
            self.update()

    def set_maximized(self, on: bool) -> None:
        self.maximized = on
        self.update()

    def set_active_window(self, on: bool) -> None:
        self.active_window = on
        self.update()

    # plain Qt mouse handling (non-Windows, or if Windows sends client messages here)
    def mouseMoveEvent(self, e):
        self.set_state(self.name_at(e.position().x()), self.pressed)

    def leaveEvent(self, e):
        self.set_state(None, None)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.set_state(self.name_at(e.position().x()), self.name_at(e.position().x()))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            n = self.name_at(e.position().x())
            fire = n is not None and n == self.pressed
            self.set_state(n, None)
            if fire:
                self.clicked.emit(n)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dpr = self.devicePixelRatioF()
        for name in self.NAMES:
            r = self.button_rect(name)
            down, hov = self.pressed == name, self.hover == name
            if name == "close" and (hov or down):
                p.fillRect(r, theme.c("close_press" if down else "close_red"))
                col = theme.c("text")
            else:
                if down:
                    p.fillRect(r, theme.c("text", 16))
                elif hov:
                    p.fillRect(r, theme.c("text", 26))
                col = theme.c("text" if self.active_window else "muted")
            pen = QPen(col, 1.0 / dpr * max(1.0, round(dpr)))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            cx, cy = r.center().x(), r.center().y()
            s = 5.0
            if name == "min":
                p.drawLine(QPointF(cx - s, cy), QPointF(cx + s, cy))
            elif name == "max" and not self.maximized:
                p.drawRoundedRect(QRectF(cx - s, cy - s, 2 * s, 2 * s), 1.5, 1.5)
            elif name == "max":
                p.drawRoundedRect(QRectF(cx - s, cy - s + 2, 2 * s - 2, 2 * s - 2), 1.2, 1.2)
                path = QPainterPath()
                path.moveTo(cx - s + 2, cy - s + 1)
                path.lineTo(cx - s + 2, cy - s)
                path.quadTo(cx - s + 2, cy - s, cx - s + 3, cy - s)
                path.lineTo(cx + s - 1, cy - s)
                path.quadTo(cx + s, cy - s, cx + s, cy - s + 1)
                path.lineTo(cx + s, cy + s - 3)
                p.drawPath(path)
            else:
                p.drawLine(QPointF(cx - s, cy - s), QPointF(cx + s, cy + s))
                p.drawLine(QPointF(cx - s, cy + s), QPointF(cx + s, cy - s))
