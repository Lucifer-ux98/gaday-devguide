"""Native glass: Windows 11 backdrop blur, accessibility probes, animation helper.

Everything that touches Windows APIs is guarded and returns False/None on failure,
so the UI falls back to solid green surfaces (still fully legible). These Windows
calls could not be run in the build environment - see docs/STATUS.md.
"""
from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, Qt, Signal
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QBrush, QColor, QPen, QLinearGradient, QPainter, QPainterPath, QRadialGradient
from PySide6.QtWidgets import QFrame, QWidget

from . import theme


class GlassState:
    """Process-wide switches read by painting code."""
    blur_active = False        # Windows acrylic really enabled behind the whole window (desktop blur)
    see_through = False        # "See-through" background: Windows blurs whatever is behind the window, live (0.15)
    see_method = ""            # "system" (Windows 11 acrylic) or "classic" (accent blur), when see_through is on
    tint_alpha = 102           # opacity of the window's own tint over that blur (Settings → Appearance → Window opacity)
    text_guard = False         # panels darken themselves so text stays readable even over a white window behind (option)
    glass = True               # in-app glass: backdrop blur of the real background behind every panel (Settings → Appearance)
    animations = True          # honours Windows 'show animations' + user setting (page fades, sidebar slide, pulses)
    motion = True              # Gaday's own Animations setting only: the thinking orbs. They are a status indicator, so
                               # Windows' 'Animation effects' switch (often off on laptops, VMs, Remote Desktop) must not
                               # freeze them (0.19)


STATE = GlassState()


# -------------------------------------------------------------------- probes

def windows_build() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        return sys.getwindowsversion().build        # type: ignore[attr-defined]
    except Exception:
        return None


def system_transparency_enabled() -> bool:
    """Windows 'Transparency effects' setting; True when unknown."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "EnableTransparency")[0])
    except OSError:
        return True


def system_animations_enabled() -> bool:
    """Windows 'Show animations' (reduced motion) setting; True when unknown."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        flag = ctypes.c_int(1)
        SPI_GETCLIENTAREAANIMATION = 0x1042
        ok = ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(flag), 0)
        return bool(flag.value) if ok else True
    except Exception:
        return True


def backdrop_supported() -> bool:
    b = windows_build()
    return bool(b and b >= 22621 and system_transparency_enabled() and not os.environ.get("GADAY_NO_BLUR"))


def enable_backdrop(hwnd: int, *, acrylic: bool = True) -> bool:
    """Ask DWM for acrylic (or Mica) behind the window. Returns True only if every call succeeded."""
    if not backdrop_supported():
        return False
    try:
        import ctypes
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        hw = wintypes.HWND(hwnd)

        def set_attr(attr: int, value: int) -> bool:
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hw, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0

        class MARGINS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]

        ok = set_attr(20, 1 if theme.is_dark() else 0)        # DWMWA_USE_IMMERSIVE_DARK_MODE (0.61: light theme: 0)
        ok &= set_attr(38, 3 if acrylic else 2)               # DWMWA_SYSTEMBACKDROP_TYPE: 3 acrylic, 2 mica
        m = MARGINS(-1, -1, -1, -1)                           # let the backdrop show through the client area
        ok &= dwm.DwmExtendFrameIntoClientArea(hw, ctypes.byref(m)) == 0
        return bool(ok)
    except Exception:
        return False


# -------------------------------------------------------------------- see-through glass (0.15)
DEFAULT_TINT_PERCENT = 40          # the other app's tint layer: black at 40 %
TINT_RANGE = (0, 100)              # 0.20: the full range. 0 % = only what is behind the window; 100 % = solid black


def glass_tint_alpha(percent) -> int:
    """Settings → Appearance → Window opacity (percent) as the alpha of the window's dark layer over what is behind it.
    Never quite 0: a fully transparent pixel lets clicks fall through to the window behind, so 0 % is alpha 1 (invisible)."""
    try:
        v = int(percent)
    except (TypeError, ValueError):
        v = DEFAULT_TINT_PERCENT
    v = max(TINT_RANGE[0], min(TINT_RANGE[1], v))
    return max(1, round(v * 255 / 100))


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class _WCA_DATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


ACCENT_DISABLED, ACCENT_ENABLE_BLURBEHIND, ACCENT_ENABLE_ACRYLICBLURBEHIND = 0, 3, 4
WCA_ACCENT_POLICY = 19
DWMWA_USE_IMMERSIVE_DARK_MODE, DWMWA_SYSTEMBACKDROP_TYPE = 20, 38
DWMSBT_NONE, DWMSBT_TRANSIENTWINDOW = 1, 3


def see_through_status(*, build: int | None = None, transparency: bool | None = None, platform: str = sys.platform,
                       env: dict | None = None) -> tuple[str, str]:
    """(method, reason). method: "system" (Windows 11 22H2+ acrylic), "classic" (Windows 10 1803+ / any Windows 11
    accent blur) or "" with the reason it is not possible, in words for the person."""
    env = os.environ if env is None else env
    if env.get("GADAY_NO_BLUR"):
        return "", "Blur is turned off (GADAY_NO_BLUR)."
    if platform != "win32":
        return "", "See-through glass needs Windows."
    b = windows_build() if build is None else build
    if not b or b < 17134:
        return "", "See-through glass needs Windows 10 version 1803 or later."
    t = system_transparency_enabled() if transparency is None else transparency
    if not t:
        return "", "Windows 'Transparency effects' is off (Settings → Personalization → Colors). Turn it on, then restart Gaday."
    return ("system" if b >= 22621 else "classic"), ""


def abgr(rgba: tuple[int, int, int, int]) -> int:
    r, g, b, a = rgba
    return (a << 24) | (b << 16) | (g << 8) | r


SEE_METHODS = ("blur", "system", "classic", "sharp")


def enable_see_through(hwnd: int, method: str, tint_rgba: tuple[int, int, int, int], *, dwm=None, user32=None) -> bool:
    """Ask Windows to show what is behind the whole window, live. The window must have a translucent background.
    ``blur`` (the default since 0.20): a plain blur with no colour of its own (ACCENT_ENABLE_BLURBEHIND), so Gaday's
    Window opacity decides exactly how much shows through. ``system``: the Windows 11 acrylic system backdrop
    (DWMSBT_TRANSIENTWINDOW), which adds Windows' own frosted grey, so the window never gets clearer than that.
    ``classic``: acrylic through the accent policy with Gaday's tint; keeps blurring while Gaday is in the background.
    ``sharp``: no blur at all; the windows behind are seen as they are, under Gaday's dark layer.
    Returns True only if Windows accepted every call."""
    import ctypes
    from ctypes import wintypes
    try:
        dwm = dwm or ctypes.windll.dwmapi
        user32 = user32 or ctypes.windll.user32
        hw = wintypes.HWND(hwnd)

        def set_attr(attr: int, value: int) -> bool:
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hw, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0

        set_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if theme.is_dark() else 0)    # 0.61: dark caption glyphs in light
        if method == "sharp":
            return True                                       # the translucent window alone shows what is behind it
        if method == "blur":
            class MARGINS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]
            dwm.DwmExtendFrameIntoClientArea(hw, ctypes.byref(MARGINS(-1, -1, -1, -1)))
            acc = _ACCENT_POLICY(ACCENT_ENABLE_BLURBEHIND, 0, 0, 0)
            data = _WCA_DATA(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p), ctypes.sizeof(acc))
            return bool(user32.SetWindowCompositionAttribute(hw, ctypes.byref(data)))
        if method == "system":
            class MARGINS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]
            ok = dwm.DwmExtendFrameIntoClientArea(hw, ctypes.byref(MARGINS(-1, -1, -1, -1))) == 0
            ok = ok and set_attr(DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_TRANSIENTWINDOW)
            return bool(ok)
        if method == "classic":
            class MARGINS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]
            dwm.DwmExtendFrameIntoClientArea(hw, ctypes.byref(MARGINS(-1, -1, -1, -1)))     # as the other app does; harmless if refused
            acc = _ACCENT_POLICY(ACCENT_ENABLE_ACRYLICBLURBEHIND, 2, abgr(tint_rgba), 0)
            data = _WCA_DATA(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p), ctypes.sizeof(acc))
            ok = bool(user32.SetWindowCompositionAttribute(hw, ctypes.byref(data)))
            if not ok:                                        # very old builds: plain blur instead of acrylic
                acc.AccentState = ACCENT_ENABLE_BLURBEHIND
                ok = bool(user32.SetWindowCompositionAttribute(hw, ctypes.byref(data)))
            return ok
    except Exception:
        return False
    return False


def disable_see_through(hwnd: int, method: str, *, dwm=None, user32=None) -> None:
    import ctypes
    from ctypes import wintypes
    try:
        hw = wintypes.HWND(hwnd)
        if method == "system":
            dwm = dwm or ctypes.windll.dwmapi
            v = ctypes.c_int(DWMSBT_NONE)
            dwm.DwmSetWindowAttribute(hw, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.byref(v), ctypes.sizeof(v))
        elif method in ("classic", "blur"):
            user32 = user32 or ctypes.windll.user32
            acc = _ACCENT_POLICY(ACCENT_DISABLED, 0, 0, 0)
            data = _WCA_DATA(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p), ctypes.sizeof(acc))
            user32.SetWindowCompositionAttribute(hw, ctypes.byref(data))
    except Exception:
        pass


def _colorref(hexcol: str) -> int:
    h = hexcol.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return r | (g << 8) | (b << 16)


DWMWA_COLOR_NONE = 0xFFFFFFFE - (1 << 32)   # as a signed int for c_int: "draw no border"


def set_dark_caption(hwnd: int, dark: bool) -> bool:
    """0.61: Windows' own caption buttons (minimise, maximise, close) drawn light (dark theme) or dark (light theme)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        v = ctypes.c_int(1 if dark else 0)
        return ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(v),
                                                         ctypes.sizeof(v)) == 0
    except Exception:
        return False


def style_native_caption(hwnd: int, caption_hex: str | None = None) -> bool:
    """Dark title bar in our colours for native windows that keep a standard frame (dialogs, and the main window when the
    edge-to-edge frame is off). Windows 11 22000+ honours the caption/border colours; Windows 10 only the dark mode flag."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        hw = wintypes.HWND(hwnd)

        def set_attr(attr: int, value: int) -> bool:
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hw, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0

        ok = set_attr(20, 1 if theme.is_dark() else 0)                           # DWMWA_USE_IMMERSIVE_DARK_MODE
        b = windows_build() or 0
        if b >= 22000:
            set_attr(35, _colorref(caption_hex or theme.LAYERS["dialog"].solid))  # DWMWA_CAPTION_COLOR
            set_attr(34, DWMWA_COLOR_NONE)        # DWMWA_BORDER_COLOR: no coloured line around windows (0.23; was green)
            set_attr(36, _colorref(theme.P["text"]))                             # DWMWA_TEXT_COLOR
        return bool(ok)
    except Exception:
        return False


def on_focus_window(win) -> None:
    """Connected to ``QGuiApplication.focusWindowChanged``: the first time a normal top-level window (a dialog, a message box,
    a file picker) gets focus, give it the dark caption in our colours. A signal, not an app-wide event filter, so it costs
    nothing per event."""
    if win is None or sys.platform != "win32" or win.property("_gaday_caption"):
        return
    from PySide6.QtCore import Qt as _Qt
    if win.flags() & (_Qt.WindowType.Popup | _Qt.WindowType.ToolTip) == _Qt.WindowType.Popup:
        return
    if win.flags() & _Qt.WindowType.FramelessWindowHint:     # 0.60: Gaday's own rounded windows have no caption
        return
    win.setProperty("_gaday_caption", True)
    style_native_caption(int(win.winId()))


def polish_menu(menu) -> None:
    """Rounded menu corners need a translucent popup window (set before it is first shown)."""
    menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    return menu


# ------------------------------------------------------------------ animation

def animate(target: QObject, prop: bytes, start, end, ms: int = 180,
            curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic, on_finished=None) -> QPropertyAnimation | None:
    """Property animation that degrades to an instant change when motion is reduced."""
    if not STATE.animations or ms <= 0:
        target.setProperty(prop.decode(), end)
        if on_finished:
            on_finished()
        return None
    a = QPropertyAnimation(target, prop, target)
    a.setDuration(ms)
    a.setStartValue(start)
    a.setEndValue(end)
    a.setEasingCurve(curve)
    if on_finished:
        a.finished.connect(on_finished)
    a.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
    return a


# -------------------------------------------------------------------- widgets

class _WallpaperRelay(QObject):
    """Lives for the whole app: the loader thread reports here, never to a window that may already be gone."""
    done = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.done.connect(self._deliver)

    @staticmethod
    def _deliver(ref, src):
        import shiboken6
        w = ref()
        if w is not None and shiboken6.isValid(w):
            w._set_desktop(src)


_RELAY: _WallpaperRelay | None = None


def _relay() -> _WallpaperRelay:
    global _RELAY
    if _RELAY is None:
        _RELAY = _WallpaperRelay()
    return _RELAY


class WindowBackground(QWidget):
    """The window's background and the backdrop source for everything inside the main window.

    * ``mode == "wallpaper"`` (default on Windows): the user's real desktop wallpaper (``wallpaper.read_desktop``), the part
      that lies behind the window on screen, softened slightly and dimmed just enough to read as dark glass. It follows
      the window when it moves and reloads when the wallpaper changes. Loading happens off the UI thread; until it is
      ready (or if no wallpaper can be read) the emerald atmosphere is shown.
    * ``mode == "atmosphere"``: Gaday's painted emerald atmosphere.
    * ``mode == "see_through"``: the window is translucent and Windows blurs whatever is behind it (other windows too,
      live). Gaday paints only a tint (Settings → Appearance → Window opacity). Used only after Windows accepted the blur.
    ``clear_rect`` is kept for the acrylic + DWM-caption-button case."""

    clear_rect = None
    wallpaper_ready = Signal(object)

    def __init__(self, parent=None, mode: str = "atmosphere"):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        from .backdrop import AtmosphereSource, SeeThroughSource
        self.atmosphere = AtmosphereSource(self)
        self.see_through = SeeThroughSource()
        self.desktop = None
        self.backdrop_source = self.atmosphere
        self.mode = "atmosphere"
        self._loading = False
        self._sig = None
        _relay()                                     # created on the UI thread, before any loader thread starts
        self._adapt_timer = QTimer(self, singleShot=True, interval=160)
        self._adapt_timer.timeout.connect(self._adapt)
        self._watch = QTimer(self, interval=15_000)
        self._watch.timeout.connect(self.check_wallpaper)
        self.set_mode(mode)

    # -- wallpaper ----------------------------------------------------------------------------------------------
    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in ("wallpaper", "atmosphere", "see_through") else "atmosphere"
        if self.mode == "see_through":
            self._watch.stop()
            self.backdrop_source = self.see_through
            self._repaint_all()
        elif self.mode == "wallpaper":
            self._watch.start()
            self.reload_wallpaper()
        else:
            self._watch.stop()
            self.backdrop_source = self.atmosphere
            self._repaint_all()

    def reload_wallpaper(self) -> None:
        if self._loading:
            return
        self._loading = True
        dpr = self.devicePixelRatioF()
        import threading

        def work():
            src = None
            try:
                from .backdrop import DesktopSource
                from .wallpaper import read_desktop
                d = read_desktop()
                if d is not None:
                    src = DesktopSource(d)
                    for radius in theme.blur_radii():
                        src.blurred(int(round(radius * dpr)))          # pre-blur off the UI thread
            except Exception:
                import logging
                logging.getLogger("gaday.wallpaper").exception("wallpaper load failed")
            _relay().done.emit(me, src)
        import weakref
        me = weakref.ref(self)
        threading.Thread(target=work, name="gaday-wallpaper", daemon=True).start()

    def _set_desktop(self, src) -> None:
        self._loading = False
        if self.mode != "wallpaper":
            return
        self.desktop = src
        self.backdrop_source = src if src is not None else self.atmosphere
        if src is not None:
            self._sig = src.desktop.signature
            self._adapt()
        self._repaint_all()

    def check_wallpaper(self) -> None:
        """Called every 15 s and when Windows announces a wallpaper change: reload only if it really changed."""
        if self.mode != "wallpaper" or self._loading:
            return
        from .wallpaper import signature
        try:
            sig = signature()
        except Exception:
            return
        if sig and sig != self._sig:
            self.reload_wallpaper()

    def window_moved(self) -> None:
        if self.desktop is not None and self.backdrop_source is self.desktop:
            self._adapt_timer.start()
            self._repaint_all()

    def _adapt(self) -> None:
        if self.desktop is not None and self.backdrop_source is self.desktop:
            try:
                self.desktop.adapt(self)
            except Exception:
                pass
            self._repaint_all()

    def restyle(self) -> None:
        """The glass style or blur strength changed: rebuild the background and every blurred copy."""
        self.atmosphere.invalidate()
        if self.atmosphere.sharp is not None:
            self.atmosphere.rebuild()
        if self.desktop is not None:
            self.desktop.invalidate()
            try:
                self.desktop.adapt(self)
            except Exception:
                pass
        self._repaint_all()

    def _repaint_all(self) -> None:
        self.update()
        for w in self.findChildren(QWidget):
            if getattr(w, "uses_backdrop", False):
                w.update()
            src = getattr(w, "backdrop_source", None)
            if src is not None and hasattr(src, "schedule"):
                src.schedule()

    # -- painting -----------------------------------------------------------------------------------------------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        if STATE.glass and self.backdrop_source is self.atmosphere:
            self.atmosphere.ensure()
        if self.desktop is not None:
            self._adapt_timer.start()

    @staticmethod
    def _frost(p: QPainter, r: QRectF) -> None:
        """0.70.5: Main background blur above 20 % lays frost over Windows' live blur (whose own strength is fixed), so 100 %
        leaves only colour and light of what is behind the window."""
        f = theme.STYLE.frost
        if f <= 0 or STATE.see_method == "sharp":
            return
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        base = theme.c("text") if theme.is_dark() else theme.c("base_hi")
        base.setAlpha(round(f * theme.FROST_MAX))
        p.fillRect(r, base)

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        src = self.backdrop_source
        if STATE.glass and src is self.see_through and STATE.see_through:
            r = QRectF(0, 0, w, h)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            tr, tg, tb, ta = theme.window_tint(STATE.tint_alpha)
            if theme.STYLE.clear:                                 # Clear: a plain black tint over Windows' live blur
                p.fillRect(r, QColor(tr, tg, tb, ta))
                self._frost(p, r)
                return
            g = QLinearGradient(0, 0, w, h)                       # Gaday's tint over Windows' live blur, a breath of emerald
            g.setColorAt(0, QColor(tr + 6, tg + 22, tb + 14, ta))
            g.setColorAt(1, QColor(tr, tg, tb, min(255, ta + 12)))
            p.fillRect(r, g)
            self._frost(p, r)
            return
        if STATE.glass and src is self.desktop and src is not None:
            r = QRectF(0, 0, w, h)
            p.fillRect(r, theme.c("ink"))
            src.draw(p, r, src.placement(self, self), theme.WALLPAPER["soft"], scale=src.units_per_px(self))
            p.fillRect(r, src.overlay)
            if not theme.STYLE.clear:
                g = QLinearGradient(0, 0, w, h)                   # a breath of emerald so it stays Gaday
                g.setColorAt(0, theme.c("emerald", 34))
                g.setColorAt(1, theme.c("ink", 20))
                p.fillRect(r, g)
        elif STATE.glass:
            self.atmosphere.ensure()
            if STATE.blur_active:
                p.setOpacity(theme.WINDOW_ALPHA_BLUR / 255)
            self.atmosphere.draw(p, QRectF(0, 0, w, h), QPointF(0, 0), 0, sharp=True)
            p.setOpacity(1.0)
        elif theme.STYLE.clear:
            p.fillRect(self.rect(), QColor(theme.CLEAR["void"]))
        else:
            a = theme.WINDOW_ALPHA_BLUR if STATE.blur_active else 255
            g = QLinearGradient(0, 0, w * 0.55, h)
            g.setColorAt(0, theme.c("base_hi", a))
            g.setColorAt(0.55, theme.c("base", a))
            g.setColorAt(1, theme.c("ink", a))
            p.fillRect(self.rect(), g)
        if self.clear_rect is not None and STATE.blur_active:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.fillRect(self.clear_rect, QColor(0, 0, 0, 0))  # noqa: colour (transparent hole, not a colour)


class GlassSurface(QFrame):
    """Rounded glass panel in one of the layers of ``theme.LAYERS``. With glass on it shows a blurred copy of what is really
    behind it (the window atmosphere, or live content for floating panels), its own tint over the tints of the glass it sits
    on, an emerald sheen, frosted grain, inner highlights and a translucent border; floating layers cast a soft painted
    shadow inside a reserved margin. With glass off: the layer's opaque colour."""

    uses_backdrop = True

    def __init__(self, parent=None, radius: int | None = None, raised: bool = False, layer: str | None = None,
                 cast_shadow: bool | None = None):
        super().__init__(parent)
        self.layer = layer or ("floating" if raised else "card")
        L = theme.LAYERS[self.layer]
        self.radius = L.radius if radius is None else radius
        self.raised = raised
        self.cast_shadow = bool(L.shadow) if cast_shadow is None else (cast_shadow and bool(L.shadow))
        self._shadow_m = (L.shadow[0] // 4 if self.cast_shadow else 0)
        if self._shadow_m:
            self.setContentsMargins(self._shadow_m, self._shadow_m // 2, self._shadow_m, self._shadow_m + L.shadow[1] // 2)
        self.flush: frozenset[str] = frozenset()       # edges that run off the window: no rounded corner, no border there
        self.flat = False                               # 0.22: no glass at all, only an optional plain shade
        self.flat_fill: QColor | None = None

    def set_flat(self, fill: QColor | None = None) -> None:
        """Make this area part of the window's one background instead of a glass panel (0.22): no edge, no corners, no
        shadow, no frost; just ``fill`` (a light shade, e.g. the slightly darker sidebar) or nothing. Glass inside it
        (the message box, cards) then sits directly on the window background."""
        self.flat, self.flat_fill = True, fill
        self.uses_backdrop = False
        self._shadow_m = 0
        self.setContentsMargins(0, 0, 0, 0)
        self.update()

    def set_layer(self, layer: str) -> None:
        self.layer = layer
        self.update()

    def set_flush(self, edges) -> None:
        """Edges ("left", "top", "right", "bottom") that touch the window's own edge. The glass is drawn past them, so the
        panel meets the window edge square and borderless there (the edge-to-edge chat panel, 0.19)."""
        edges = frozenset(edges)
        if edges != self.flush:
            self.flush = edges
            self.update()

    def glass_rect(self) -> QRectF:
        L = theme.LAYERS[self.layer]
        m = self._shadow_m
        r = QRectF(self.rect()).adjusted(m, m // 2, -m, -(m + (L.shadow[1] // 2 if L.shadow and m else 0)))
        r = r.adjusted(1, 1, -1, -1)
        if self.flush:
            k = self.radius + 4
            r = r.adjusted(-k if "left" in self.flush else 0, -k if "top" in self.flush else 0,
                           k if "right" in self.flush else 0, k if "bottom" in self.flush else 0)
        return r

    def paintEvent(self, _):
        from .backdrop import find_source, glass_ancestors, paint_glass, paint_shadow
        if self.flat:
            if self.flat_fill is not None:
                p = QPainter(self)
                p.fillRect(self.rect(), self.flat_fill)
                p.end()
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.glass_rect()
        if self._shadow_m:
            paint_shadow(p, r, self.radius, self.layer, self._shadow_m)
        src, origin = find_source(self)
        scale = src.units_per_px(self) if src is not None else 1.0
        host = None
        w = self.parentWidget()
        while w is not None and getattr(w, "backdrop_source", None) is None and not w.isWindow():
            w = w.parentWidget()
        host = w
        paint_glass(p, r, self.radius, self.layer, source=src, origin=origin + r.topLeft() * scale,
                    ancestors=glass_ancestors(self, host), enabled=STATE.glass, scale=scale,
                    see_through=STATE.see_through and self.window().testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
