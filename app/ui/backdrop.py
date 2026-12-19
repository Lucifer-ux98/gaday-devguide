"""Real backdrop blur for Gaday's glass, inside the app (it does not depend on Windows acrylic).

Qt cannot blur "whatever is behind a widget" by itself, so Gaday does what a compositor does, at the app level:

1. **A real background.** ``render_atmosphere`` paints the window's atmosphere (deep forest gradient, emerald glows, thin
   aurora lines, bokeh) into an image. The window shows it sharp; gaps between panels show it sharp.
2. **Blurred copies of what is behind.** Every glass surface asks ``find_source`` for the image of what lies behind it and
   paints the matching region of a blurred copy (each layer has its own blur radius), then its translucent tint, an
   emerald sheen, a faint frosted grain, inner highlights and a translucent border. Because the region is taken from the
   surface's current position, the background moves correctly behind panels when they scroll or move.
3. **Live content behind floating glass.** ``LiveSource`` re-renders the actual widgets behind a floating surface (the chat
   messages under the composer) and blurs them, throttled, whenever they change.
4. **Popups and dialogs** (separate windows) capture the main window's rendering behind them when shown or moved
   (``capture_behind``); any part outside the main window gets the solid fallback colour.

Blur: premultiplied image, downscaled, three box passes per axis (≈ Gaussian), scaled back up smoothly (numpy).
Blurred images are cached per radius and rebuilt only when the window size changes (debounced). With glass turned off
(Settings → Appearance), everything paints the opaque fallback colours. Windows acrylic, when available, still blurs the
desktop behind the whole window as an extra layer.
"""
from __future__ import annotations

import math
import random
import weakref

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient, QRegion)
from PySide6.QtWidgets import QApplication, QWidget

from . import theme

FMT = QImage.Format.Format_ARGB32_Premultiplied


# ------------------------------------------------------------------------------------------------------- blur
def _to_np(img: QImage) -> np.ndarray:
    img = img.convertToFormat(FMT)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), np.uint8, count=img.sizeInBytes()).reshape(h, bpl)
    return buf[:, : w * 4].reshape(h, w, 4).astype(np.float32)


def _from_np(a: np.ndarray) -> QImage:
    a = np.ascontiguousarray(np.clip(a + 0.5, 0, 255).astype(np.uint8))
    h, w = a.shape[:2]
    return QImage(a.data, w, h, w * 4, FMT).copy()


def _box(a: np.ndarray, r: int, axis: int) -> np.ndarray:
    if r < 1:
        return a
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    p = np.pad(a, pad, mode="edge")
    c = np.cumsum(p, axis=axis, dtype=np.float32)
    n = a.shape[axis]
    hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return (hi - lo) / (2 * r + 1)


def blur_small(img: QImage, radius: float) -> tuple[QImage, int]:
    """Blurred copy kept at reduced resolution (a blurred image has no fine detail to keep): returns (image, factor), the
    image being ``factor`` times smaller than ``img``. Painting scales it back up smoothly. σ ≈ radius / 2 (pixels of img)."""
    if radius < 1 or img.isNull():
        return img, 1
    w, h = img.width(), img.height()
    f = max(1, int(radius / 3))
    sw, sh = max(1, w // f), max(1, h // f)
    small = img.convertToFormat(FMT).scaled(sw, sh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    a = _to_np(small)
    sigma = radius / 2.0 / f
    r = max(1, int(round((math.sqrt(4.0 * sigma * sigma + 1.0) - 1.0) / 2.0)))
    for _ in range(3):
        a = _box(a, r, 1)
        a = _box(a, r, 0)
    if theme.STYLE.clear:
        a = saturate(a, theme.CLEAR["saturate"])                  # Clear style: colours behind the glass stay lively
    return _from_np(a), f


def saturate(a: np.ndarray, k: float) -> np.ndarray:
    """Saturation × ``k`` on premultiplied BGRA (CSS ``saturate()``): each channel moves away from the pixel's luminance."""
    lum = a[..., 0:1] * 0.0722 + a[..., 1:2] * 0.7152 + a[..., 2:3] * 0.2126
    out = a.copy()
    out[..., :3] = np.clip(lum + (a[..., :3] - lum) * k, 0, a[..., 3:4])
    return out


def blur(img: QImage, radius: float) -> QImage:
    """Gaussian-like blur of ``radius`` device pixels (σ ≈ radius / 2). Size and device pixel ratio are preserved."""
    if radius < 1 or img.isNull():
        return img.copy()
    small, _f = blur_small(img, radius)
    out = small.scaled(img.width(), img.height(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    out.setDevicePixelRatio(img.devicePixelRatio())
    return out


def luminance_peak(img: QImage, rect: QRect | None = None, pct: float = 99.5) -> str:
    """The bright end (percentile of luminance) of an image region, as #RRGGBB."""
    a = _to_np(img if rect is None else img.copy(rect))[..., :3]
    if a.size == 0:
        return "#000000"          # noqa: colour (empty region: black, not a UI colour)
    rgb = a[..., ::-1].reshape(-1, 3)
    lum = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]
    i = int(np.argsort(lum)[min(len(lum) - 1, int(len(lum) * pct / 100))])
    r, g, b = rgb[i]
    return "#%02X%02X%02X" % (int(r), int(g), int(b))


# ------------------------------------------------------------------------------------------------ atmosphere
def render_ambient(w: int, h: int, dpr: float = 1.0) -> QImage:
    """Clear style's background when nothing real is behind the glass: a near-black base with a few big, soft white light
    spots, so the blur always has something to show (the other app's ``.ambient``)."""
    W, H = max(1, int(w * dpr)), max(1, int(h * dpr))
    img = QImage(W, H, FMT)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor(theme.CLEAR["void"]))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    m = max(w, h)
    for cx, cy, rr, a in theme.CLEAR["ambient"]:
        rg = QRadialGradient(cx * w, cy * h, rr * m)
        rg.setColorAt(0, QColor(*theme.white(a)))
        rg.setColorAt(0.62, QColor(*theme.white(0.0)))
        rg.setColorAt(1, QColor(*theme.white(0.0)))
        p.fillRect(QRectF(0, 0, w, h), rg)
    p.end()
    return img


def render_background(w: int, h: int, dpr: float = 1.0) -> QImage:
    return render_ambient(w, h, dpr) if theme.STYLE.clear else render_atmosphere(w, h, dpr)


def render_atmosphere(w: int, h: int, dpr: float = 1.0, seed: int = 7) -> QImage:
    """The window background: everything glass panels blur. Deterministic for a given size."""
    W, H = max(1, int(w * dpr)), max(1, int(h * dpr))
    img = QImage(W, H, FMT)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor(theme.P["ink"]))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, w * 0.7, h)
    g.setColorAt(0.0, QColor(theme.P["base_hi"]))
    g.setColorAt(0.5, QColor(theme.P["base"]))
    g.setColorAt(1.0, QColor(theme.P["ink"]))
    p.fillRect(QRectF(0, 0, w, h), g)
    m = max(w, h)
    for cx, cy, rr, tok, a in theme.ATMOSPHERE["glows"]:
        rg = QRadialGradient(cx * w, cy * h, rr * m)
        c = QColor(theme.P[tok])
        c.setAlpha(a)
        rg.setColorAt(0, c)
        c2 = QColor(c)
        c2.setAlpha(int(a * 0.35))
        rg.setColorAt(0.45, c2)
        c3 = QColor(c)
        c3.setAlpha(0)
        rg.setColorAt(1, c3)
        p.fillRect(QRectF(0, 0, w, h), rg)
    rnd = random.Random(seed)
    # aurora ribbons: a wide soft glow and a thin bright core, so blur visibly changes them
    for i, (y0, amp, tok, a) in enumerate(theme.ATMOSPHERE["ribbons"]):
        path = QPainterPath(QPointF(-0.05 * w, y0 * h))
        path.cubicTo(QPointF(0.3 * w, (y0 - amp) * h), QPointF(0.6 * w, (y0 + amp) * h), QPointF(1.05 * w, (y0 - amp * 0.4) * h))
        for width, alpha in ((34.0, a // 7), (9.0, a // 3), (1.4, a)):
            lg = QLinearGradient(0, 0, w, 0)
            c = QColor(theme.P[tok])
            c0 = QColor(c)
            c0.setAlpha(0)
            c.setAlpha(alpha)
            lg.setColorAt(0, c0)
            lg.setColorAt(0.25 + 0.1 * i, c)
            lg.setColorAt(0.8, c)
            lg.setColorAt(1, c0)
            pen = QPen(QBrush(lg), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
    # bokeh: soft discs and thin rings of light
    n = theme.ATMOSPHERE["bokeh"]
    for _ in range(n):
        x, y = rnd.random() * w, rnd.random() * h
        r = 4 + rnd.random() ** 2 * 46
        tok = rnd.choice(("mint", "jade", "aurora", "forest_hi"))
        c = QColor(theme.P[tok])
        c.setAlpha(int(10 + rnd.random() * 34))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(x, y), r, r)
        if rnd.random() < 0.45:
            ring = QColor(theme.P["mint"])
            ring.setAlpha(int(18 + rnd.random() * 26))
            p.setPen(QPen(ring, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(x, y), r, r)
    # vignette keeps the edges deep
    vg = QRadialGradient(w * 0.5, h * 0.45, m * 0.75)
    v0 = QColor(theme.P["ink"])
    v0.setAlpha(0)
    v1 = QColor(theme.P["ink"])
    v1.setAlpha(theme.ATMOSPHERE.get("vignette", 120))
    vg.setColorAt(0.55, v0)
    vg.setColorAt(1.0, v1)
    p.fillRect(QRectF(0, 0, w, h), vg)
    p.end()
    return img


_NOISE: QImage | None = None


def noise_tile() -> QImage:
    """A small frosted-grain tile (painted at very low opacity on glass)."""
    global _NOISE
    if _NOISE is None:
        rng = np.random.default_rng(3)
        n = 96
        v = rng.integers(0, 256, size=(n, n), dtype=np.uint8)
        a = np.zeros((n, n, 4), np.float32)
        lum = v.astype(np.float32)
        alpha = np.where(lum > 128, 4.0, 3.0)
        g = np.where(lum > 128, 255.0, 0.0) * alpha / 255.0
        a[..., 0] = g
        a[..., 1] = g
        a[..., 2] = g
        a[..., 3] = alpha
        _NOISE = _from_np(a)
    return _NOISE


# --------------------------------------------------------------------------------------------------- sources
class BackdropSource:
    """A sharp image of what lies behind some area plus cached blurred copies (kept small). Coordinates: "source units"
    (logical pixels of the host for in-app sources, physical screen pixels for the desktop wallpaper)."""

    overlay: QColor | None = None              # a tint that is part of the backdrop itself (the dimming over a wallpaper)

    def __init__(self, image: QImage | None = None, logical_size: tuple[int, int] | None = None):
        self._sharp = image
        self._blurred: dict[int, tuple[QImage, int]] = {}
        self.logical = logical_size or ((int(image.width() / image.devicePixelRatio()), int(image.height() / image.devicePixelRatio()))
                                        if image is not None else (0, 0))
        self.version = 0

    def set_image(self, image: QImage, logical_size: tuple[int, int]) -> None:
        self._sharp = image
        self.logical = logical_size
        self._blurred.clear()
        self.version += 1

    def invalidate(self) -> None:
        """Drop the blurred copies (the glass style or blur strength changed)."""
        self._blurred.clear()
        self.version += 1

    @property
    def sharp(self) -> QImage | None:
        return self._sharp

    def image_px_per_unit(self) -> float:
        if self._sharp is None or not self.logical[0]:
            return 1.0
        return self._sharp.width() / self.logical[0]

    def units_per_px(self, widget: QWidget | None = None) -> float:
        """Source units per logical pixel of a widget that samples this source."""
        return 1.0

    def placement(self, widget: QWidget, host: QWidget) -> QPointF:
        """``widget``'s top-left in source units (``host`` = the widget that owns this source)."""
        return QPointF(widget.mapTo(host, QPoint(0, 0))) if widget is not host else QPointF(0, 0)

    def blurred(self, radius_px: int) -> tuple[QImage, int] | None:
        """Blurred copy for a radius in image pixels: (small image, reduction factor)."""
        if self._sharp is None:
            return None
        key = max(0, int(radius_px))
        got = self._blurred.get(key)
        if got is None:
            got = blur_small(self._sharp, key) if key > 0 else (self._sharp, 1)
            self._blurred[key] = got
        return got

    def draw(self, p: QPainter, target: QRectF, origin: QPointF, radius: float, *, sharp: bool = False, scale: float = 1.0) -> bool:
        """Paint the part of the (blurred) image behind ``target``. ``origin`` = target's top-left in source units,
        ``radius`` in logical pixels, ``scale`` = source units per logical pixel. False when there is nothing to paint."""
        if self._sharp is None:
            return False
        k = self.image_px_per_unit()
        got = (self._sharp, 1) if sharp else self.blurred(int(round(radius * scale * k)))
        if got is None:
            return False
        img, f = got
        src = QRectF(origin.x() * k / f, origin.y() * k / f, target.width() * scale * k / f, target.height() * scale * k / f)
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(target, img, src)
        p.restore()
        return True


class LiveSource(BackdropSource):
    """Backdrop for a floating surface over changing content (the composer over the chat). ``render_fn(painter, rect)``
    paints what is behind ``rect`` (in the host's coordinates); ``schedule()`` re-renders, throttled."""

    def __init__(self, host: QWidget, render_fn, interval_ms: int = 45):
        super().__init__()
        self.host = host
        self.render_fn = render_fn
        self._timer = QTimer(host, singleShot=True, interval=interval_ms)
        self._timer.timeout.connect(self.refresh)
        self.listeners: list = []

    def schedule(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def refresh(self) -> None:
        w, h = self.host.width(), self.host.height()
        if w < 2 or h < 2:
            return
        dpr = self.host.devicePixelRatioF()
        img = QImage(int(w * dpr), int(h * dpr), FMT)
        img.setDevicePixelRatio(dpr)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        try:
            self.render_fn(p, QRect(0, 0, w, h))
        finally:
            p.end()
        self.set_image(img, (w, h))
        for fn in list(self.listeners):
            fn()


class SeeThroughSource(BackdropSource):
    """The see-through background: Windows itself blurs whatever is behind the window (live, other windows included), so
    there is nothing for Gaday to draw. Panels paint only their tint, sheen, grain and edges over that blur."""

    see_through = True

    def draw(self, p, target, origin, radius, scale=1.0) -> None:
        return None


class AtmosphereSource(BackdropSource):
    """The main window's background image; re-rendered (debounced) when the window size changes."""

    def __init__(self, host: QWidget):
        super().__init__()
        self.host = host
        self._timer = QTimer(host, singleShot=True, interval=140)
        self._timer.timeout.connect(self.rebuild)

    def ensure(self) -> None:
        w, h = self.host.width(), self.host.height()
        if self._sharp is None:
            self.rebuild()
        elif (w, h) != self.logical:
            self._timer.start()                      # keep showing the stretched old image while the user resizes

    def rebuild(self) -> None:
        w, h = max(1, self.host.width()), max(1, self.host.height())
        self.set_image(render_background(w, h, self.host.devicePixelRatioF()), (w, h))
        self.host.update()
        for wdg in self.host.findChildren(QWidget):
            if getattr(wdg, "uses_backdrop", False):
                wdg.update()


class DesktopSource(BackdropSource):
    """The user's real desktop wallpaper (``wallpaper.read_desktop``), in physical screen pixels. A widget samples the part
    that lies behind it on screen, so the window looks like glass over the desktop; moving the window only moves the
    sampling (no re-blur). ``overlay`` dims the wallpaper so it reads as dark glass; its strength adapts to the brightness
    of the wallpaper behind the window (see ``adapt``)."""

    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.origin_v = desktop.origin
        img = desktop.image
        self.set_image(img, (img.width(), img.height()))
        self.overlay = self.clear_overlay() if theme.STYLE.clear else theme.c("ink", theme.WALLPAPER["dim"])
        self.peaks: dict[int, str] = {}
        self._region_peaks: dict[tuple, str] = {}

    def units_per_px(self, widget: QWidget | None = None) -> float:
        return widget.devicePixelRatioF() if widget is not None else 1.0

    def placement(self, widget: QWidget, host: QWidget) -> QPointF:
        from .wallpaper import client_origin_physical
        win = widget.window()
        dpr = widget.devicePixelRatioF()
        local = QPointF(widget.mapTo(win, QPoint(0, 0))) if widget is not win else QPointF(0, 0)
        o = client_origin_physical(win)
        if o is None:                                         # not Windows: Qt global (logical) coordinates x DPR
            g = win.mapToGlobal(QPoint(0, 0))
            o = (g.x() * dpr, g.y() * dpr)
        return QPointF(o[0] - self.origin_v[0] + local.x() * dpr, o[1] - self.origin_v[1] + local.y() * dpr)

    def adapt(self, host: QWidget) -> None:
        """Measure how bright the wallpaper behind the window is (per blur level) and set the dimming so the window stays
        dark glass on any wallpaper. Called after the window moves or resizes (debounced)."""
        o = self.placement(host, host)
        s = host.devicePixelRatioF()
        region = QRect(int(o.x()), int(o.y()), max(1, int(host.width() * s)), max(1, int(host.height() * s)))
        region = region.intersected(QRect(0, 0, self._sharp.width(), self._sharp.height()))
        if region.isEmpty():
            return
        self.peaks.clear()
        for radius in theme.blur_radii():
            px = int(round(radius * s))
            img, f = self.blurred(px)
            r = QRect(region.x() // f, region.y() // f, max(1, region.width() // f), max(1, region.height() // f))
            self.peaks[px] = luminance_peak(img, r.intersected(QRect(0, 0, img.width(), img.height())))
        soft_peak = self.peaks[int(round(theme.WALLPAPER["soft"] * s))]
        self.overlay = self.clear_overlay() if theme.STYLE.clear else theme.c("ink", theme.dim_alpha_for(soft_peak))

    @staticmethod
    def clear_overlay() -> QColor:
        """Clear style: the neutral black tint over the wallpaper (Settings → Appearance → Window opacity)."""
        from .glass import STATE
        return QColor(*theme.window_tint(STATE.tint_alpha))

    def peak_under(self, radius: int, origin: QPointF | None = None, size: tuple[float, float] | None = None) -> str | None:
        """Brightest blurred-wallpaper colour behind a panel (``origin``/``size`` in source units) or the whole window, after
        the dimming. Measured on the small blurred copy, cached per rounded region."""
        if self.overlay is None:
            return None
        if origin is None or size is None:
            pk = self.peaks.get(radius)
        else:
            got = self._blurred.get(int(round(radius)))
            if got is None:
                pk = self.peaks.get(radius)
            else:
                img, f = got
                key = (int(radius), int(origin.x() // 24), int(origin.y() // 24), int(size[0] // 24), int(size[1] // 24), self.version)
                pk = self._region_peaks.get(key)
                if pk is None:
                    r = QRect(int(origin.x() / f), int(origin.y() / f), max(1, int(size[0] / f)), max(1, int(size[1] / f)))
                    r = r.intersected(QRect(0, 0, img.width(), img.height()))
                    pk = luminance_peak(img, r) if not r.isEmpty() else self.peaks.get(radius)
                    if len(self._region_peaks) > 400:
                        self._region_peaks.clear()
                    self._region_peaks[key] = pk
        if pk is None:
            return None
        c = self.overlay
        return theme.over((c.red(), c.green(), c.blue(), c.alpha()), pk)


# Backdrops of popups/dialogs. Kept here, keyed by the C++ object, because Qt creates some popups itself (combo-box lists,
# tooltips) and Python attributes set on their temporary wrappers would be lost.
_POPUP_SOURCES: dict[int, BackdropSource | None] = {}


def _key(w: QObject) -> int:
    import shiboken6
    return int(shiboken6.getCppPointer(w)[0])


def set_popup_source(w: QWidget, src: BackdropSource | None) -> None:
    k = _key(w)
    if k not in _POPUP_SOURCES:
        w.destroyed.connect(lambda *_a, k=k: _POPUP_SOURCES.pop(k, None))
    _POPUP_SOURCES[k] = src


def source_of(w: QWidget) -> BackdropSource | None:
    src = getattr(w, "backdrop_source", None)
    if src is None:
        try:
            src = _POPUP_SOURCES.get(_key(w))
        except Exception:
            src = None
    return src


def find_source(widget: QWidget) -> tuple[BackdropSource | None, QPointF]:
    """The nearest ancestor (or the window) that provides a backdrop, and ``widget``'s position in its coordinates."""
    w = widget.parentWidget()
    while w is not None:
        src = source_of(w)
        if src is not None:
            return src, src.placement(widget, w)
        if w.isWindow():
            break
        w = w.parentWidget()
    top = widget.window()
    src = source_of(top)
    if src is not None:
        return src, src.placement(widget, top)
    return None, QPointF(0, 0)


def glass_ancestors(widget: QWidget, stop: QWidget | None = None) -> list[str]:
    """Layers of glass surfaces between ``widget`` and its backdrop host, outermost first."""
    out = []
    w = widget.parentWidget()
    while w is not None and w is not stop and source_of(w) is None:
        layer = getattr(w, "layer", None)
        if layer in theme.LAYERS and getattr(w, "uses_backdrop", False):
            out.append(layer)
        if w.isWindow():
            break
        w = w.parentWidget()
    return out[::-1]


# ---------------------------------------------------------------------------------------------------- painting
def _sheen(p: QPainter, rect: QRectF, L) -> None:
    sh = QLinearGradient(rect.topLeft(), QPointF(rect.left() + rect.width() * 0.55, rect.top() + rect.height() * 0.9))
    sh.setColorAt(0.0, theme.c("mint", L.sheen))
    sh.setColorAt(0.35, theme.c("emerald", L.sheen // 2))
    sh.setColorAt(1.0, theme.c("emerald", 0))
    path = QPainterPath()
    path.addRoundedRect(rect, 0, 0)
    p.fillPath(path, sh)


def paint_glass(p: QPainter, rect: QRectF, radius: float, layer: str, *, source: BackdropSource | None, origin: QPointF,
                ancestors: list[str] = (), enabled: bool = True, border: bool = True, sheen: bool = True, scale: float = 1.0,
                see_through: bool = False) -> None:
    """One glass material: backdrop blur + tints + sheen + grain + inner highlights + border. Solid when disabled."""
    if theme.STYLE.clear:
        return paint_clear(p, rect, radius, layer, source=source, origin=origin, ancestors=ancestors, enabled=enabled,
                           border=border, scale=scale, see_through=see_through)
    L = theme.LAYERS[layer]
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(path)
    glass_on = enabled and source is not None and source.sharp is not None
    from .glass import STATE
    see = enabled and see_through and STATE.see_through          # only surfaces inside the see-through main window
    if see and (source is None or getattr(source, "see_through", False)):
        # see-through: the window behind is already blurred by Windows; earlier panels' tints are already painted below us
        r_, g_, b_, a_ = theme.see_through_tint(layer, tuple(ancestors), STATE.tint_alpha, STATE.text_guard)
        p.fillPath(path, QColor(r_, g_, b_, a_))
        if sheen:
            _sheen(p, rect, L)
        p.fillRect(rect, QBrush(noise_tile()))
    elif glass_on:
        if not see:
            p.fillPath(path, QColor(L.solid))                     # under the backdrop: covers parts outside the source
        source.draw(p, rect, origin, theme.layer_blur(layer), scale=scale)
        if source.overlay is not None:
            p.fillPath(path, source.overlay)
        for anc in ancestors:
            p.fillPath(path, theme.layer_fill(anc, True))
        tint = theme.layer_fill(layer, True)
        under = None
        if see:                                                   # live content (the composer) over the see-through window
            r_, g_, b_, a_ = theme.see_through_tint(layer, tuple(ancestors), STATE.tint_alpha, STATE.text_guard)
            tint = QColor(r_, g_, b_, a_)
        elif hasattr(source, "peak_under"):
            k = source.image_px_per_unit()
            px = int(round(theme.layer_blur(layer) * scale * k))
            under = source.peak_under(px, origin, (rect.width() * scale, rect.height() * scale))
        if under is not None:                                     # a bright wallpaper: make this glass dark enough to read
            r_, g_, b_, a_ = theme.readable_tint(L.tint, L.solid, under)
            tint = QColor(r_, g_, b_, a_)
        p.fillPath(path, tint)
        if sheen:
            _sheen(p, rect, L)
        p.fillRect(rect, QBrush(noise_tile()))
    else:
        p.fillPath(path, QColor(L.solid))
    # inner highlight hugging the top edge, fading down
    hl = theme.c("highlight")
    hl.setAlpha(L.highlight)
    fade = QLinearGradient(0, rect.top(), 0, rect.top() + max(14.0, radius * 1.6))
    fade.setColorAt(0, hl)
    hl0 = QColor(hl)
    hl0.setAlpha(0)
    fade.setColorAt(1, hl0)
    p.setPen(QPen(QBrush(fade), 1.2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(0.8, 1.2, -0.8, 0), radius, radius)
    p.restore()
    if border:
        # translucent border: brighter at the top-left, quieter at the bottom-right (light from above)
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        b1 = theme.c("border_hi")
        b1.setAlpha(min(255, L.border + 34))
        b2 = theme.c("border")
        b2.setAlpha(max(10, L.border - 10))
        bg.setColorAt(0, b1)
        bg.setColorAt(1, b2)
        p.setPen(QPen(QBrush(bg), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def paint_clear(p: QPainter, rect: QRectF, radius: float, layer: str, *, source: BackdropSource | None, origin: QPointF,
                ancestors=(), enabled: bool = True, border: bool = True, scale: float = 1.0, see_through: bool = False) -> None:
    """The Clear glass style (the other app's recipe): what is behind, blurred (24 px, saturated 165 %), then a nearly
    transparent white fill (5 %), a 1 px top highlight (7 %) and a 1 px white edge (10 %). No colour of its own."""
    from .glass import STATE
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(path)
    see = enabled and see_through and STATE.see_through
    under = None
    if not enabled:
        p.fillPath(path, QColor(theme.CLEAR["solid"]))
    elif see and (source is None or getattr(source, "see_through", False)):
        # Windows already blurs what is behind the window; the panels under this one are painted below it already
        under = theme.over(theme.window_tint(STATE.tint_alpha), theme.SEE_THROUGH["worst"])
        for anc in ancestors:
            for f in theme.clear_fills(anc, under, STATE.text_guard):
                under = theme.over(f, under)
    elif source is not None and source.sharp is not None:
        if not see:
            p.fillPath(path, QColor(theme.CLEAR["void"]))         # parts outside the source
        source.draw(p, rect, origin, theme.layer_blur(layer), scale=scale)
        if source.overlay is not None:
            p.fillPath(path, source.overlay)
        if hasattr(source, "peak_under"):
            k = source.image_px_per_unit()
            under = source.peak_under(int(round(theme.layer_blur(layer) * scale * k)), origin, (rect.width() * scale, rect.height() * scale))
        elif see:
            under = theme.over(theme.window_tint(STATE.tint_alpha), theme.SEE_THROUGH["worst"])
        for anc in ancestors:                                      # the panels this one sits on (they are covered by the backdrop)
            for f in theme.clear_fills(anc, under, STATE.text_guard):
                p.fillPath(path, QColor(*f))
                under = theme.over(f, under) if under else None
    else:
        p.fillPath(path, QColor(theme.CLEAR["solid"]))
    if enabled:
        for f in theme.clear_fills(layer, under, STATE.text_guard):
            p.fillPath(path, QColor(*f))
    # the thin highlight on the top edge (inset 0 1px 0 white 7 %)
    p.setPen(QPen(QColor(*theme.white(theme.CLEAR["highlight"])), 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    top = rect.top() + 1.5
    p.drawLine(QPointF(rect.left() + radius * 0.6, top), QPointF(rect.right() - radius * 0.6, top))
    p.restore()
    if border:
        p.setPen(QPen(QColor(*theme.white(theme.CLEAR["border"])), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)


def paint_shadow(p: QPainter, rect: QRectF, radius: float, layer: str, margin: int) -> None:
    L = theme.LAYERS[layer]
    if not L.shadow or margin <= 0:
        return
    _, dy, alpha = L.shadow
    steps = max(3, margin // 2)
    for i in range(steps, 0, -1):
        grow = i * margin / steps
        sp = QPainterPath()
        sp.addRoundedRect(rect.adjusted(-grow * 0.6, -grow * 0.3 + dy * 0.4, grow * 0.6, grow * 0.6 + dy * 0.4),
                          radius + grow * 0.5, radius + grow * 0.5)
        p.fillPath(sp, theme.c("shadow", int(alpha / (steps * 1.6))))


# ------------------------------------------------------------------------------------- popups and dialogs
_MAIN: "weakref.ReferenceType[QWidget] | None" = None


def register_main_window(win: QWidget) -> None:
    global _MAIN
    _MAIN = weakref.ref(win)


def main_window() -> QWidget | None:
    return _MAIN() if _MAIN is not None else None


def capture_behind(top: QWidget) -> BackdropSource | None:
    """Render the main window's content that lies behind the top-level window ``top`` (excluding ``top`` itself)."""
    win = main_window()
    if win is None or win is top or not win.isVisible():
        return None
    central = win.centralWidget() if hasattr(win, "centralWidget") else win
    if central is None:
        return None
    w, h = top.width(), top.height()
    if w < 2 or h < 2:
        return None
    dpr = top.devicePixelRatioF()
    img = QImage(int(w * dpr), int(h * dpr), FMT)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)
    tl = central.mapFromGlobal(top.mapToGlobal(QPoint(0, 0)))
    region = QRect(tl, top.size()).intersected(central.rect())
    if not region.isEmpty():
        p = QPainter(img)
        central.render(p, region.topLeft() - tl, QRegion(region), QWidget.RenderFlag.DrawChildren | QWidget.RenderFlag.DrawWindowBackground)
        p.end()
    return BackdropSource(img, (w, h))


class PopupGlass(QObject):
    """Application-wide: menus, combo-box lists, tooltips and dialogs get the glass material over a blurred capture of the
    main window behind them. Only ``Polish`` is looked at globally; the rest is per popup."""

    POPUP_CLASSES = ("QMenu", "QComboBoxPrivateContainer", "QTipLabel")

    def __init__(self, enabled_fn):
        super().__init__()
        self.enabled_fn = enabled_fn

    @staticmethod
    def kind_of(w: QWidget) -> str | None:
        name = w.metaObject().className()
        if name in ("QMenu",) or w.inherits("QMenu"):
            return "popover"
        if name in ("QComboBoxPrivateContainer", "QTipLabel"):
            return "popover"
        if w.inherits("QDialog") and w.isWindow():
            return "dialog"
        return None

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.Type.Polish and isinstance(obj, QWidget) and obj.isWindow():
            k = self.kind_of(obj)
            if k and not obj.property("_gaday_glass"):
                obj.setProperty("_gaday_glass", k)
                if k == "popover":
                    obj.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                obj.installEventFilter(_PER_POPUP)
        return False


class _PerPopup(QObject):
    def __init__(self):
        super().__init__()
        self._timers: dict[int, QTimer] = {}

    def eventFilter(self, obj, ev):
        t = ev.type()
        kind = obj.property("_gaday_glass") if isinstance(obj, QWidget) else None
        if not kind:
            return False
        if t == QEvent.Type.Show or (t == QEvent.Type.Resize and obj.isVisible()):
            self.recapture(obj)
            if obj.metaObject().className() == "QComboBoxPrivateContainer":
                for ch in obj.findChildren(QWidget):
                    if ch.inherits("QAbstractItemView"):
                        ch.viewport().setAutoFillBackground(False)
                        ch.setAutoFillBackground(False)
        elif t == QEvent.Type.Move and obj.isVisible():
            k = _key(obj)
            tm = self._timers.get(k)
            if tm is None:
                tm = QTimer(singleShot=True, interval=60)
                tm.timeout.connect(lambda o=obj: (self.recapture(o), o.update()))
                self._timers[k] = tm
                obj.destroyed.connect(lambda *_a, k=k: self._timers.pop(k, None))
            tm.start()
        elif t == QEvent.Type.Paint:
            if kind == "dialog" and obj.property("frameless"):
                return False                     # 0.60: only its own rounded panel shows; the capture still feeds that glass
            from .glass import STATE
            p = QPainter(obj)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            r = QRectF(obj.rect())
            rad = theme.RADIUS["md"] if kind == "popover" else 0
            paint_glass(p, r, rad, kind, source=source_of(obj), origin=QPointF(0, 0), enabled=STATE.glass, border=kind == "popover")
            p.end()
            # the combo list's container only paints an opaque frame: ours replaces it (its list paints itself on top)
            return obj.metaObject().className() == "QComboBoxPrivateContainer"
        return False

    @staticmethod
    def recapture(obj: QWidget) -> None:
        from .glass import STATE
        src = None
        if STATE.glass:
            try:
                src = capture_behind(obj)
            except Exception:
                src = None
        set_popup_source(obj, src)


_PER_POPUP = _PerPopup()


def glassify_popup(w: QWidget, kind: str = "popover") -> None:
    """Give a custom popup window (for example the answer details card) the same glass as menus and tooltips."""
    w.setProperty("_gaday_glass", kind)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    w.installEventFilter(_PER_POPUP)
_POPUP_GLASS: PopupGlass | None = None


def uninstall_popup_glass(app: QApplication | None = None) -> None:
    global _POPUP_GLASS
    app = app or QApplication.instance()
    if app is not None and _POPUP_GLASS is not None:
        app.removeEventFilter(_POPUP_GLASS)
    _POPUP_GLASS = None


def install_popup_glass(app: QApplication | None = None) -> None:
    global _POPUP_GLASS
    app = app or QApplication.instance()
    if app is None or _POPUP_GLASS is not None:
        return
    _POPUP_GLASS = PopupGlass(lambda: True)
    app.installEventFilter(_POPUP_GLASS)
    app.aboutToQuit.connect(lambda: uninstall_popup_glass(app))
