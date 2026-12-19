"""Small shared widgets and helpers."""
from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from . import glass, theme

GIB = 1024 ** 3


def fmt_bytes(n: int | float) -> str:
    n = float(n)
    for unit, div in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= div:
            return f"{n / div:.1f} {unit}" if unit != "MB" else f"{n / div:.0f} {unit}"
    return f"{int(n)} B"


def label(text: str = "", role: str | None = None, wrap: bool = False, parent=None) -> QLabel:
    lb = QLabel(text, parent)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse) if wrap else None
    return lb


def button(text: str, kind: str | None = None, parent=None, tip: str | None = None) -> QPushButton:
    if kind == "primary":                       # call-to-action: painted in the logo's style (cta.py, 0.25)
        from .cta import CtaButton
        b = CtaButton(text, parent)
    else:
        b = QPushButton(text, parent)
    if kind:
        b.setProperty("kind", kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    return b


def set_prop(w: QWidget, name: str, value) -> None:
    """Set a dynamic property and re-polish so the style sheet re-evaluates."""
    w.setProperty(name, value)
    w.style().unpolish(w)
    w.style().polish(w)


def shadow(w: QWidget, blur: int = 28, alpha: int = 90) -> None:
    fx = QGraphicsDropShadowEffect(w)
    fx.setBlurRadius(blur)
    fx.setOffset(0, 6)
    fx.setColor(theme.c("shadow", alpha))
    w.setGraphicsEffect(fx)


def ThinkingOrbs(parent=None):
    """The chat's thinking indicator: the thinking orbs of Jakub Antalik (MIT), see app/ui/orbs."""
    from .orbs.widget import OrbIndicator
    return OrbIndicator(parent)


class PulseDot(QWidget):
    """Mint dot that breathes while something is genuinely in progress."""

    def __init__(self, parent=None, size: int = 10):
        super().__init__(parent)
        self.setFixedSize(size + 4, size + 4)
        self._level = 1.0
        self._anim: QPropertyAnimation | None = None

    def _get(self) -> float:
        return self._level

    def _set(self, v: float) -> None:
        self._level = v
        self.update()

    level = Property(float, _get, _set)

    def start(self) -> None:
        if not glass.STATE.animations:
            self._set(1.0)
            return
        if self._anim is None:
            a = QPropertyAnimation(self, b"level", self)
            a.setDuration(900)
            a.setStartValue(0.35)
            a.setKeyValueAt(0.5, 1.0)
            a.setEndValue(0.35)
            a.setLoopCount(-1)
            a.setEasingCurve(QEasingCurve.Type.InOutSine)
            self._anim = a
        self._anim.start()

    def stop(self) -> None:
        if self._anim:
            self._anim.stop()
        self._set(1.0)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = theme.c("mint")
        col.setAlphaF(self._level)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(self.rect().adjusted(2, 2, -2, -2))


TOAST_BOTTOM = 150      # keeps notices clear of the message box and Send button


class Toast(QWidget):
    """Brief non-blocking notification anchored to the bottom-right of its parent."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 16, 10)
        self._text = QLabel(self)
        self._text.setWordWrap(True)
        lay.addWidget(self._text)
        self._kind = "info"
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._fade_out)
        self._opacity = 1.0

    def show_message(self, text: str, kind: str = "info", ms: int = 4200) -> None:
        self._kind = kind
        self._text.setText(text)
        self.setFixedWidth(min(420, max(220, self.parentWidget().width() // 2)))
        self.adjustSize()
        self.move(self.parentWidget().width() - self.width() - 24, self.parentWidget().height() - self.height() - TOAST_BOTTOM)
        self.recapture()
        self.raise_()
        self.show()
        self._timer.start(ms)
        self._fx.setOpacity(1.0)
        glass.animate(self._fx, b"opacity", 0.0, 1.0, 160)

    def _fade_out(self) -> None:
        glass.animate(self._fx, b"opacity", 1.0, 0.0, 220, on_finished=self.hide)

    def recapture(self) -> None:
        """The app content behind the notice, blurred by the glass painter (live content, not a flat colour)."""
        from .backdrop import capture_behind
        try:
            self.backdrop_source = capture_behind(self) if glass.STATE.glass else None
        except Exception:
            self.backdrop_source = None

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.isVisible():
            self.recapture()

    def paintEvent(self, _):
        from PySide6.QtCore import QPointF, QRectF
        from .backdrop import paint_glass
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = {"error": "danger", "warn": "warn", "ok": "mint"}.get(self._kind)
        r = theme.RADIUS["md"]
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        paint_glass(p, rect, r, "popover", source=getattr(self, "backdrop_source", None), origin=QPointF(1, 1), enabled=glass.STATE.glass)
        if edge:
            pen = theme.c(edge)
            pen.setAlpha(200)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), r, r)


class SectionHeader(QPushButton):
    """A sidebar section heading that opens and closes its section (0.19): the small caption text on the left and a
    chevron on the right (pointing down when open, right when closed). A real checkable button, so Tab, Space and screen
    readers work; ``toggled(bool)`` says whether the section is now open."""

    def __init__(self, text: str, opened: bool = True, parent=None):
        super().__init__(text, parent)
        self.setCheckable(True)
        self.setChecked(opened)
        self.setProperty("kind", "section")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(text.title())
        self.setFixedHeight(24)
        self._hover = False
        self.toggled.connect(self._sync_tip)
        self._sync_tip(opened)

    def _sync_tip(self, opened: bool) -> None:
        self.setToolTip(f"Hide {self.text().lower()}" if opened else f"Show {self.text().lower()}")
        self.setAccessibleDescription("open" if opened else "closed")
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _):
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QFont, QPainterPath, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        if self._hover or self.hasFocus():
            path = QPainterPath()
            path.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), theme.RADIUS["sm"], theme.RADIUS["sm"])
            p.fillPath(path, theme.c("text", 14))
        # 0.66.1: in the Light theme the headings use the darker secondary black (the faint one read too pale there)
        col = theme.c("text" if self._hover else "muted") if not theme.is_dark() else theme.c("muted" if self._hover else "faint")
        f = QFont(self.font())
        f.setPointSizeF(theme.TYPE["caption"])
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.4)
        p.setFont(f)
        p.setPen(col)
        p.drawText(r.adjusted(6, 0, -24, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        pen = QPen(col, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx, cy, s = r.right() - 12, r.center().y(), 3.5
        if self.isChecked():          # open: chevron down
            pts = [QPointF(cx - s, cy - s / 2), QPointF(cx, cy + s / 2), QPointF(cx + s, cy - s / 2)]
        else:                         # closed: chevron right
            pts = [QPointF(cx - s / 2, cy - s), QPointF(cx + s / 2, cy), QPointF(cx - s / 2, cy + s)]
        p.drawPolyline(pts)
        p.end()
