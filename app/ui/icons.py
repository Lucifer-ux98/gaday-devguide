"""Outline icons (one consistent style: 24 px grid, 1.8 px rounded strokes) and the glass icon button used by the composer.

Icons are small inline SVGs drawn for Gaday (no icon font or downloaded asset), recoloured per state from the design tokens.
``IconButton`` is a real QPushButton: Tab focus, Space/Enter, accessible name and description, tooltip, checkable look.
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton

from . import theme

_HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="COLOR" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
ICONS = {
    "arrow-down": '<path d="M12 5v14.2"/><path d="M6.2 13.4L12 19.2l5.8-5.8"/>',
    "attach": '<path d="M20.5 11.2l-8.3 8.3a5.3 5.3 0 0 1-7.5-7.5l8.6-8.6a3.5 3.5 0 0 1 5 5l-8.6 8.6a1.7 1.7 0 0 1-2.5-2.5l7.9-7.9"/>',
    "library": '<path d="M3.5 5.5c2.9-1.2 5.8-1.1 8.5.9 2.7-2 5.6-2.1 8.5-.9v13c-2.9-1.2-5.8-1.1-8.5.9-2.7-2-5.6-2.1-8.5-.9z"/><path d="M12 6.4v13"/>',
    "globe": '<circle cx="12" cy="12" r="8.8"/><path d="M3.2 12h17.6"/><path d="M12 3.2c2.4 2.4 3.6 5.3 3.6 8.8s-1.2 6.4-3.6 8.8c-2.4-2.4-3.6-5.3-3.6-8.8S9.6 5.6 12 3.2z"/>',
    "folder": '<path d="M3.5 7.2a1.9 1.9 0 0 1 1.9-1.9h3.8l2 2.1h7.4a1.9 1.9 0 0 1 1.9 1.9v8.1a1.9 1.9 0 0 1-1.9 1.9H5.4a1.9 1.9 0 0 1-1.9-1.9z"/>',
    "workspace": '<rect x="3.2" y="4.6" width="17.6" height="14.8" rx="2.4"/><path d="M7.2 9.6l3 2.6-3 2.6"/><path d="M12.4 15.2h4.4"/>',
    "mic": '<rect x="9" y="3.2" width="6" height="11" rx="3"/><path d="M5.6 11.2a6.4 6.4 0 0 0 12.8 0"/><path d="M12 17.6v3.2"/><path d="M8.8 20.8h6.4"/>',
    "headphones": '<path d="M4 15.5v-3.2a8 8 0 0 1 16 0v3.2"/><rect x="3.4" y="14.2" width="4.2" height="6" rx="1.6"/><rect x="16.4" y="14.2" width="4.2" height="6" rx="1.6"/>',
    "copy": '<rect x="8.4" y="8.4" width="11.6" height="11.6" rx="2.4"/><path d="M15.6 5.2V5a1.8 1.8 0 0 0-1.8-1.8H5A1.8 1.8 0 0 0 3.2 5v8.8A1.8 1.8 0 0 0 5 15.6h.2"/>',
    "check": '<path d="M5 12.6l4.4 4.4L19 7.4"/>',
    "regenerate": '<path d="M19.6 12a7.6 7.6 0 1 1-2.3-5.4"/><path d="M19.6 4.2v4.4h-4.4"/>',
    "info": '<circle cx="12" cy="12" r="8.8"/><path d="M12 11v5.4"/><circle cx="12" cy="7.8" r="0.4" fill="COLOR"/>',
    "skill": '<path d="M12 3.2l1.9 5.1 5.1 1.9-5.1 1.9L12 17.2l-1.9-5.1-5.1-1.9 5.1-1.9z"/><path d="M18.6 15.4l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
    "model": '<rect x="6.6" y="6.6" width="10.8" height="10.8" rx="2.2"/><rect x="9.9" y="9.9" width="4.2" height="4.2" rx="0.8"/><path d="M9.6 3.4v3.2M14.4 3.4v3.2M9.6 17.4v3.2M14.4 17.4v3.2M3.4 9.6h3.2M3.4 14.4h3.2M17.4 9.6h3.2M17.4 14.4h3.2"/>',
    "speaker": '<path d="M4.2 9.4h3.2l4.6-4v13.2l-4.6-4H4.2z"/><path d="M15.4 9a4.3 4.3 0 0 1 0 6"/><path d="M18.1 6.3a8.1 8.1 0 0 1 0 11.4"/>',
    "speaker-off": '<path d="M4.2 9.4h3.2l4.6-4v13.2l-4.6-4H4.2z"/><path d="M15.8 9.6l4.8 4.8M20.6 9.6l-4.8 4.8"/>',
    "dictate": '<path d="M4 20l1.1-4.2L15.3 5.6a2 2 0 0 1 2.9 2.9L8 18.8z"/><path d="M13.6 7.3l2.9 2.9"/><path d="M17.2 15.4a3.1 3.1 0 0 1 0 4.2"/><path d="M19.6 13.2a6.3 6.3 0 0 1 0 8.6"/>',
    "translate": '<path d="M3.6 5.4h8.6"/><path d="M7.9 3.4v2"/><path d="M5.4 5.4c.8 3.1 2.9 5.6 5.8 6.9"/><path d="M10.6 5.4c-.6 3.3-2.8 6.2-6.2 7.9"/><path d="M12.6 20.6l4.1-9.2 4.1 9.2"/><path d="M14.1 17.3h5.2"/>',
    "send": '<path d="M12 19.5V5"/><path d="M6.2 10.8L12 5l5.8 5.8"/>',
    "close": '<path d="M6.4 6.4l11.2 11.2M17.6 6.4L6.4 17.6"/>',
    "sun": '<circle cx="12" cy="12" r="3.8"/><path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M5.6 18.4l1.6-1.6M16.8 7.2l1.6-1.6"/>',   # 0.70.5
    "moon": '<path d="M19.4 14.6A7.6 7.6 0 0 1 9.4 4.6a7.6 7.6 0 1 0 10 10z"/>',                                      # 0.70.5
    "contrast": '<circle cx="12" cy="12" r="8.2"/><path d="M12 3.8v16.4a8.2 8.2 0 0 0 0-16.4z" fill="COLOR"/>',     # 0.70.5: Appearance
    "pin": '<path d="M9.2 3.6h5.6l-.9 5.2 3.6 3.4v1.6H6.5v-1.6l3.6-3.4z"/><path d="M12 13.8v6.6"/>',   # 0.68: always on top
    "intel": '<circle cx="12" cy="12" r="8.4"/><circle cx="12" cy="12" r="4.6"/><path d="M12 12l5.6-5.6"/><circle cx="12" cy="12" r="1.2" fill="COLOR"/>',   # 0.69: Intelligence
    "sliders": '<path d="M4 7.2h9.2M17.6 7.2H20M4 16.8h2.6M11.2 16.8H20"/><circle cx="15.4" cy="7.2" r="2.2"/><circle cx="8.8" cy="16.8" r="2.2"/>',   # 0.80.12: Dive's settings
    "gear": '<path d="M18.55 9.53 L20.89 9.63 L20.89 14.37 L18.55 14.47 L18.38 14.89 L19.96 16.61 L16.61 19.96 L14.89 18.38 L14.47 18.55 L14.37 20.89 L9.63 20.89 L9.53 18.55 L9.11 18.38 L7.39 19.96 L4.04 16.61 L5.62 14.89 L5.45 14.47 L3.11 14.37 L3.11 9.63 L5.45 9.53 L5.62 9.11 L4.04 7.39 L7.39 4.04 L9.11 5.62 L9.53 5.45 L9.63 3.11 L14.37 3.11 L14.47 5.45 L14.89 5.62 L16.61 4.04 L19.96 7.39 L18.38 9.11Z"/><circle cx="12" cy="12" r="3.1"/>',   # 0.80.13: DevGuide's Ollama and models
    "stop": '<rect x="6.8" y="6.8" width="10.4" height="10.4" rx="2.2" fill="COLOR"/>',
}
_CACHE: dict[tuple, QPixmap] = {}


def svg(name: str, color: str) -> bytes:
    return (_HEAD + ICONS[name] + "</svg>").replace("COLOR", color).encode()


def pixmap(name: str, color: str, size: int = 18, dpr: float = 1.0) -> QPixmap:
    key = (name, color, size, round(dpr, 2))
    pm = _CACHE.get(key)
    if pm is None:
        px = max(1, int(size * dpr))
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
        r = QSvgRenderer(QByteArray(svg(name, color)))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p, QRectF(0, 0, px, px))
        p.end()
        pm.setDevicePixelRatio(dpr)
        _CACHE[key] = pm
    return pm


class IconButton(QPushButton):
    """Compact icon-only glass button. kind: "tool" (toolbar), "primary" (Send), "danger" (Stop).
    ``active`` (dynamic property) = a toggle that is on (Web, Files, Library, Hands-free, listening)."""

    SIZE = 34
    ICON = 18

    def __init__(self, icon: str, tip: str, name: str, kind: str = "tool", parent=None, size: int | None = None,
                 icon_size: int | None = None):
        super().__init__("", parent)
        self.kind = kind
        self.icon_name = icon
        if size is not None:                       # e.g. the small actions under a message
            self.SIZE = size
        if icon_size is not None:
            self.ICON = icon_size
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(tip)
        self.setAccessibleName(name)
        self.setAccessibleDescription(tip)
        self.setProperty("active", "false")
        self._hover = False

    def set_icon(self, icon: str, *, name: str | None = None, tip: str | None = None, kind: str | None = None) -> None:
        self.icon_name = icon
        if name is not None:
            self.setAccessibleName(name)
        if tip is not None:
            self.setToolTip(tip)
            self.setAccessibleDescription(tip)
        if kind is not None:
            self.kind = kind
        self.update()

    def is_active(self) -> bool:
        return self.property("active") == "true"

    def event(self, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.Type.DynamicPropertyChange:
            self.update()
        return super().event(e)

    def sizeHint(self) -> QSize:
        return QSize(self.SIZE, self.SIZE)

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
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        en, down, act = self.isEnabled(), self.isDown(), self.is_active()
        path = QPainterPath()
        rad = r.height() / 2 if self.kind != "tool" else theme.RADIUS["md"] - 2
        path.addRoundedRect(r, rad, rad)
        fill, border, icon = None, None, theme.P["muted"]
        if self.kind == "primary" and en:                    # Send: the logo-style call-to-action (cta.py, 0.25)
            from .cta import paint_cta
            paint_cta(p, r, rad, hover=self._hover, down=down, enabled=True, focus=self.hasFocus())
            pm = pixmap(self.icon_name, theme.CTA["text"], self.ICON, self.devicePixelRatioF())
            s = self.ICON
            p.drawPixmap(QPointF((self.width() - s) / 2, (self.height() - s) / 2), pm)
            return
        if self.kind == "primary":
            fill = QColor(theme.P["forest_press"] if down else theme.P["forest_hi"] if self._hover else theme.P["forest"]) if en else theme.c("glass")
            border = theme.c("forest_hi") if en else theme.c("border")
            icon = theme.P["text"] if en else theme.P["faint"]
        elif self.kind == "danger":
            fill = theme.c("danger", 70 if self._hover or down else 46)
            border = theme.c("danger", 170)
            icon = theme.P["text"]
        else:
            if act:
                fill = QColor(theme.P["forest_press"] if down else theme.P["forest"])
                border = theme.c("forest_hi")
                icon = theme.P["mint"]
            elif down:
                fill, border, icon = theme.c("glass"), theme.c("border_hi"), theme.P["text"]
            elif self._hover and en:
                fill, border, icon = theme.c("glass_hi"), theme.c("border_hi"), theme.P["text"]
            if not en:
                icon = theme.P["faint"]
        if fill is not None:
            p.fillPath(path, fill)
            if self.kind != "tool" or act:                     # a soft top highlight on filled buttons (glass bead)
                hl = theme.c("highlight", 60)
                p.save()
                p.setClipPath(path)
                p.setPen(QPen(hl, 1.0))
                p.drawRoundedRect(r.adjusted(0.6, 0.9, -0.6, 0), rad, rad)
                p.restore()
        if border is not None:
            p.setPen(QPen(border, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        if self.hasFocus() and en:
            ring = theme.c("mint", 210)
            p.setPen(QPen(ring, 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(-0.8, -0.8, 0.8, 0.8), rad + 1, rad + 1)
        pm = pixmap(self.icon_name, icon, self.ICON, self.devicePixelRatioF())
        s = self.ICON
        p.drawPixmap(QPointF((self.width() - s) / 2, (self.height() - s) / 2), pm)
