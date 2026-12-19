"""Qt drawing of the thinking orbs (port of thinking-orbs by Jakub Antalik, MIT).

``ThinkingOrb`` paints one finished frame from ``engine.frame`` with QPainter: lines first, then the z-sorted grey dots,
mirrored for a dark background (near dots read bright), exactly like the original's 2D-canvas painter. Like the original:
  * one shared clock, so every orb on screen is in phase
  * two tuned sizes, 64 (avatar scale) and 20 (inline with text) — separate designs, not a scale factor
  * a still, representative frame when Gaday's Animations setting is off (Windows' switch does not stop them)
  * no work while hidden: the timer only runs while the widget is visible

``OrbIndicator`` is the chat's thinking indicator: an orb plus a caption ("Thinking…", "Searching…").
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from . import engine as E

_T0 = time.monotonic()
FRAME_MS = 16


def clock() -> float:
    """Seconds on the shared clock (the original uses performance.now())."""
    return time.monotonic() - _T0


def _animations_on() -> bool:
    """Gaday's own Animations setting. Deliberately not Windows' 'Animation effects': the orbs say "working", and a frozen
    orb on a PC with that switch off looked like a hang (0.19)."""
    try:
        from app.ui.glass import STATE
        return bool(STATE.motion)
    except Exception:
        return True


class ThinkingOrb(QWidget):
    def __init__(self, state: str = "breathing", size: int = 64, *, dark: bool = True, speed: float = 1.0, parent=None):
        super().__init__(parent)
        self._state, self._size, self.dark, self.speed = state, size, dark, speed
        self.paused = False
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self.update)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._label()

    # -- state ---------------------------------------------------------------------------------------
    @property
    def state(self) -> str:
        return self._state

    @property
    def orb_size(self) -> int:
        return self._size

    def set_state(self, state: str) -> None:
        if state not in E.STATE_TO_MODE:
            state = "working"
        if state != self._state:
            self._state = state
            self._label()
            self.update()

    def set_orb_size(self, size: int) -> None:
        size = 20 if size == 20 else 64
        if size != self._size:
            self._size = size
            self.setFixedSize(size, size)
            self.update()

    def _label(self) -> None:
        self.setAccessibleName(E.LABELS[self._state])

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    # -- animation -----------------------------------------------------------------------------------
    @property
    def animating(self) -> bool:
        return self._timer.isActive()

    def _sync_timer(self) -> None:
        want = self.isVisible() and not self.paused and _animations_on()
        if want and not self._timer.isActive():
            self._timer.start()
        elif not want and self._timer.isActive():
            self._timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        self._sync_timer()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._sync_timer()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self._sync_timer()

    def current_t(self) -> float:
        r = E.resolve(self._state, self._size)
        if not _animations_on():
            return E.STATIC_T
        return clock() * r.speed * self.speed

    # -- painting ------------------------------------------------------------------------------------
    def paintEvent(self, _):
        if self.isVisible():
            self._sync_timer()
        dots, lines = E.frame(self._state, self._size, self.current_t())
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_frame(p, dots, lines, self.dark)
        p.end()


def ink(white: float, dark: bool) -> int:
    w = min(1.0, max(0.0, white))
    return E.jround((1 - w if dark else w) * 255)


def emerald(white: float, dark: bool, alpha: float) -> QColor:
    """Gaday's colour for an orb element (0.25): the original's grey level becomes a point between deep green (far)
    and bright mint (near), so the orbs glow emerald like the logo instead of white. Depth reads exactly as before."""
    from app.ui.theme import ORB
    t = ink(white, dark) / 255
    (r0, g0, b0), (r1, g1, b1) = ORB["far"], ORB["near"]
    return QColor(round(r0 + (r1 - r0) * t), round(g0 + (g1 - g0) * t), round(b0 + (b1 - b0) * t),
                  max(0, min(255, int(round(alpha * 255)))))


def paint_frame(p: QPainter, dots, lines, dark: bool) -> None:
    """The original's painter: lines first (so nodes sit on their edges), then dots in z order (in emerald, 0.25)."""
    for x1, y1, x2, y2, white, a, w in lines:
        pen = QPen(emerald(white, dark, a))
        pen.setWidthF(w)
        p.setPen(pen)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    p.setPen(Qt.PenStyle.NoPen)
    for x, y, _z, r, white, a in dots:
        p.setBrush(emerald(white, dark, a))
        p.drawEllipse(QPointF(x, y), r, r)


class OrbIndicator(QWidget):
    """The chat's thinking indicator: a thinking orb and its caption. ``start``/``stop`` show and hide it."""

    def __init__(self, parent=None, state: str = "breathing", size: int = 64):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(10)
        self.orb = ThinkingOrb(state, size)
        lay.addWidget(self.orb, 0, Qt.AlignmentFlag.AlignVCenter)
        self.text = QLabel(E.LABELS[state])
        self.text.setProperty("role", "muted")
        lay.addWidget(self.text, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addStretch(1)
        self.setAccessibleName(E.LABELS[state])

    @property
    def caption(self) -> str:
        return self.text.text()

    @property
    def state(self) -> str:
        return self.orb.state

    @property
    def running(self) -> bool:
        return not self.isHidden()

    def set_state(self, state: str, size: int | None = None, caption: str | None = None) -> None:
        self.orb.set_state(state)
        if size is not None:
            self.orb.set_orb_size(size)
        self.text.setText(caption if caption is not None else E.LABELS[self.orb.state])
        self.setAccessibleName(self.text.text())

    def set_caption(self, text: str) -> None:            # kept for callers of the earlier indicator
        self.text.setText(text or E.LABELS[self.orb.state])

    def start(self) -> None:
        self.show()
        self.orb._sync_timer()

    def stop(self) -> None:
        self.hide()
        self.orb._sync_timer()
