"""Call-to-action buttons in the style of Gaday's logo: faceted emerald glass with see-through seams (0.32).

Every primary button ("New chat", Send, "Set up", "Install…", "Start project") is painted here instead of by the style
sheet, the way the logo's "G" is built:
  * the logo's own colours, sampled from assets/logo.png (theme.CTA): vivid emerald on the lit facets, through a mid
    green, to the deep shade of the shaded ones
  * the button is cut into a few slanted glass facets, each shaded on its own (alternately lighter and darker), with a
    fine bright bevel along its edges
  * between the facets run thin **transparent** seams, like the gaps between the logo's blocks: whatever is behind
    the button (the glass, the wallpaper) shows through them
  * a soft white reflection on the first facet, like the shine on the logo's top-left blocks
  * white, bold text with a soft shadow so it stays readable

(0.25–0.31 drew a neural-network mesh of mint lines instead.) The facet layout is built once per button size and
cached, so it is stable between repaints and cheap to paint.
"""
from __future__ import annotations

import random
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QPushButton

from . import theme

# the logo's emerald, from its lit facets to its deep ones (tokens in theme.CTA)
TOP, MID, DEEP, SHINE = (QColor(theme.CTA[k]) for k in ("top", "mid", "deep", "shine"))
BEVEL, RIM = (QColor(*theme.CTA[k]) for k in ("bevel", "rim"))
SEAM_W = 1.6          # width of a see-through seam, px
SHADES = (1.08, 0.78, 1.0, 0.7, 1.04)      # each facet a little lighter or darker, like the logo's blocks


@lru_cache(maxsize=128)
def seams(w: int, h: int) -> tuple[tuple[float, float], ...]:
    """The slanted cuts across a w×h button, as (x at the top, x at the bottom). They alternate direction ("/" then
    "\\"), so the facets come out as trapezoids and triangles like the logo's blocks. One cut on a small round button,
    up to four on a wide one. Deterministic for a given size."""
    rnd = random.Random(w * 7919 + h * 104729)
    n = max(1, min(4, round(w / 85)))
    out = []
    for i in range(n):
        cx = w * (i + 1) / (n + 1) + rnd.uniform(-0.08, 0.08) * w / (n + 1)
        lean = h * rnd.uniform(0.35, 0.6) * (1 if i % 2 == 0 else -1)
        out.append((cx + lean / 2, cx - lean / 2))
    return tuple(out)


def facets(w: float, h: float) -> list[QPolygonF]:
    """The glass pieces between the seams (before rounding to the button's outline)."""
    cuts = [(-h, -h)] + list(seams(max(1, int(w)), max(1, int(h)))) + [(w + h, w + h)]
    out = []
    for (t0, b0), (t1, b1) in zip(cuts, cuts[1:]):
        out.append(QPolygonF([QPointF(t0, 0), QPointF(t1, 0), QPointF(b1, h), QPointF(b0, h)]))
    return out


def paint_cta(p: QPainter, rect: QRectF, radius: float, *, hover: bool = False, down: bool = False,
              enabled: bool = True, focus: bool = False) -> QPainterPath:
    """Paint the button body (facets, seams, shine, rim, focus ring); returns its outline path."""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if not enabled:
        p.fillPath(path, theme.c("glass"))
        p.setPen(QPen(theme.c("border"), 1.0))
        p.drawPath(path)
        p.restore()
        return path
    # paint the glass into its own image first, so the seams can really be cut out (transparent) before it is shown
    dpr = max(1.0, p.device().devicePixelRatioF() if p.device() is not None else 1.0)
    w, h = rect.width(), rect.height()
    img = QImage(max(1, int(w * dpr + 0.5)), max(1, int(h * dpr + 0.5)), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)
    q = QPainter(img)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    local = QPainterPath()
    local.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    q.setClipPath(local)
    lift = 1.16 if hover and not down else 0.82 if down else 1.0
    for i, poly in enumerate(facets(w, h)):
        k = SHADES[i % len(SHADES)] * lift
        b = poly.boundingRect()
        if i % 2 == 0:                                          # alternate the light's direction, facet by facet
            g = QLinearGradient(b.topLeft(), QPointF(b.right(), b.bottom()))
        else:
            g = QLinearGradient(QPointF(b.right(), b.top()), b.bottomLeft())
        g.setColorAt(0.0, _shade(TOP, k * 1.05))
        g.setColorAt(0.55, _shade(MID, k))
        g.setColorAt(1.0, _shade(DEEP, k * 1.25))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(g)
        q.drawPolygon(poly)
        q.setBrush(Qt.BrushStyle.NoBrush)                       # a fine bright bevel along the facet's edges
        q.setPen(QPen(QColor(BEVEL.red(), BEVEL.green(), BEVEL.blue(), 120 if hover else 90), 1.0))
        q.drawPolygon(poly)
    # glossy reflections, like the logo's: a soft white bloom at the top left and one thin diagonal glint
    rg = QRadialGradient(QPointF(w * 0.1, 0), max(w * 0.3, h * 1.2))
    rg.setColorAt(0.0, QColor(SHINE.red(), SHINE.green(), SHINE.blue(), 120 if hover else 95))
    rg.setColorAt(1.0, QColor(SHINE.red(), SHINE.green(), SHINE.blue(), 0))
    q.fillRect(QRectF(0, 0, w, h), rg)
    cuts = seams(max(1, int(w)), max(1, int(h)))
    t, bt = cuts[0]
    glint = QLinearGradient(QPointF(0, 0), QPointF(0, h))
    glint.setColorAt(0.0, QColor(SHINE.red(), SHINE.green(), SHINE.blue(), 0))
    glint.setColorAt(0.35, QColor(SHINE.red(), SHINE.green(), SHINE.blue(), 110 if hover else 80))
    glint.setColorAt(1.0, QColor(SHINE.red(), SHINE.green(), SHINE.blue(), 0))
    q.setPen(QPen(glint, 1.2))
    off = min(10.0, w * 0.06)
    q.drawLine(QPointF(t + off, 0), QPointF(bt + off, h))
    # the seams: cut out, so the background shows through like the gaps in the logo
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    q.setPen(QPen(QColor(RIM.red(), RIM.green(), RIM.blue(), 235), SEAM_W))   # only the alpha counts: 92 % cut away
    for top, bottom in seams(max(1, int(w)), max(1, int(h))):
        q.drawLine(QPointF(top, -1), QPointF(bottom, h + 1))
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    q.setClipping(False)
    q.setPen(QPen(QColor(RIM.red(), RIM.green(), RIM.blue(), RIM.alpha()), 1.0))   # the dark rim around the logo's blocks
    q.drawPath(local)
    q.end()
    p.drawImage(rect.topLeft(), img)
    edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())         # a bright glass edge along the top
    edge.setColorAt(0.0, QColor(BEVEL.red(), BEVEL.green(), BEVEL.blue(), 170))
    edge.setColorAt(0.5, QColor(BEVEL.red(), BEVEL.green(), BEVEL.blue(), 0))
    p.setPen(QPen(edge, 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    if focus:
        p.setPen(QPen(theme.c("mint", 220), 1.6))
        p.drawRoundedRect(rect.adjusted(-1.2, -1.2, 1.2, 1.2), radius + 1, radius + 1)
    p.restore()
    return path


def _shade(c: QColor, k: float) -> QColor:
    return QColor(min(255, int(c.red() * k)), min(255, int(c.green() * k)), min(255, int(c.blue() * k)))


class CtaButton(QPushButton):
    """A primary button painted in the logo's style (see module docstring). Behaves as a normal QPushButton."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setProperty("kind", "primary")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hover = False

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        en = self.isEnabled()
        paint_cta(p, r, theme.RADIUS["md"], hover=self._hover, down=self.isDown(), enabled=en, focus=self.hasFocus() and en)
        f = self.font()
        f.setBold(True)
        p.setFont(f)
        text_rect = r.adjusted(12, 0, -12, 0)
        icon = self.icon()
        if not icon.isNull():
            s = self.iconSize()
            fm = p.fontMetrics()
            total = s.width() + 6 + fm.horizontalAdvance(self.text())
            x = r.center().x() - total / 2
            icon.paint(p, int(x), int(r.center().y() - s.height() / 2), s.width(), s.height())
            text_rect = QRectF(x + s.width() + 6, r.top(), total - s.width() - 6, r.height())
        if en:
            p.setPen(QColor(*theme.CTA["shadow"]))     # a soft shadow under the text keeps it readable on the glass
            p.drawText(text_rect.translated(0, 1), int(Qt.AlignmentFlag.AlignCenter), self.text())
            p.setPen(QColor(theme.CTA["text"]))
        else:
            p.setPen(QColor(theme.P["faint"]))
        p.drawText(text_rect, int(Qt.AlignmentFlag.AlignCenter), self.text())
        p.end()
