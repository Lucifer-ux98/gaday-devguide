"""The user's real desktop wallpaper, as Windows shows it on each monitor, composed into one image of the virtual desktop
(physical pixels) so glass can show exactly the part of the wallpaper that lies behind the window.

Where the wallpaper comes from (Windows):
1. ``IDesktopWallpaper`` (COM, Windows 8+): per monitor, the wallpaper file, the monitor rectangle, the position mode
   (center, tile, stretch, fit, fill, span) and the background colour. This handles different pictures per monitor.
2. Fallback: ``SystemParametersInfo(SPI_GETDESKWALLPAPER)`` + ``HKCU\\Control Panel\\Desktop`` (WallpaperStyle /
   TileWallpaper) + the monitor rectangles, and finally the copy Windows keeps itself
   (``%APPDATA%\\Microsoft\\Windows\\Themes\\TranscodedWallpaper``), which also covers Spotlight and slideshows.
Slideshows (0.15): when ``IDesktopWallpaper::GetStatus`` reports a slideshow (or the reported path is not a picture), the
copies Windows writes for the picture on screen right now (``Themes\\Transcoded_000``… per monitor, else
``TranscodedWallpaper``) are used, and their file times are part of the change signature, so a slideshow step is noticed
by the 15-second check.
3. A solid-colour desktop (no picture) gives that colour.

``compose()`` (pure Qt, unit-tested on any OS) draws each monitor's picture the way Windows does. Nothing here changes the
wallpaper; it is only read. The Win32 parts could not be run in the build environment (Linux) and are fully guarded:
any failure means "no wallpaper" and Gaday uses its emerald atmosphere instead.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

log = logging.getLogger("gaday.wallpaper")

CENTER, TILE, STRETCH, FIT, FILL, SPAN = 0, 1, 2, 3, 4, 5
POSITION_NAMES = {CENTER: "center", TILE: "tile", STRETCH: "stretch", FIT: "fit", FILL: "fill", SPAN: "span"}
MAX_SIDE = 4096                       # pictures are read at most this large (a 16k photo would only waste memory)


@dataclass
class Monitor:
    rect: QRect                       # physical pixels, virtual-desktop coordinates
    path: str = ""                    # wallpaper file ("" = none)
    position: int = FILL
    color: str = "#000000"            # noqa: colour (Windows' default desktop colour, data not UI)


@dataclass
class Desktop:
    image: QImage                     # the virtual desktop, physical pixels
    origin: tuple[int, int]           # virtual-desktop coordinates of image pixel (0, 0)
    signature: tuple = field(default_factory=tuple)


def registry_position(style: str | int | None, tile: str | int | None) -> int:
    """HKCU\\Control Panel\\Desktop WallpaperStyle/TileWallpaper → position mode."""
    try:
        s, t = int(style or 0), int(tile or 0)
    except (TypeError, ValueError):
        return FILL
    if t == 1:
        return TILE
    return {0: CENTER, 2: STRETCH, 6: FIT, 10: FILL, 22: SPAN}.get(s, FILL)


def load_image(path: str) -> QImage | None:
    if not path or not os.path.isfile(path):
        return None
    r = QImageReader(path)
    r.setAutoTransform(True)
    if not r.canRead():                                     # TranscodedWallpaper has no extension: let Qt sniff it
        r = QImageReader(path, b"jpg")
        r.setAutoTransform(True)
    size = r.size()
    if size.isValid() and max(size.width(), size.height()) > MAX_SIDE:
        size.scale(MAX_SIDE, MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio)
        r.setScaledSize(size)
    img = r.read()
    return None if img.isNull() else img


def place(img_w: int, img_h: int, area: QRect, position: int) -> QRectF:
    """Where Windows draws a picture of img_w x img_h in ``area`` for a position mode (TILE handled by the caller)."""
    aw, ah = area.width(), area.height()
    if position == STRETCH:
        return QRectF(area)
    if position in (FIT, FILL, SPAN):
        sx, sy = aw / img_w, ah / img_h
        s = min(sx, sy) if position == FIT else max(sx, sy)
        w, h = img_w * s, img_h * s
        return QRectF(area.x() + (aw - w) / 2, area.y() + (ah - h) / 2, w, h)
    return QRectF(area.x() + (aw - img_w) / 2, area.y() + (ah - img_h) / 2, img_w, img_h)     # CENTER


def compose(monitors: list[Monitor], loader=load_image) -> Desktop | None:
    """One image of the whole virtual desktop, each monitor drawn as Windows draws it."""
    if not monitors:
        return None
    vx = min(m.rect.left() for m in monitors)
    vy = min(m.rect.top() for m in monitors)
    vr = max(m.rect.right() + 1 for m in monitors)
    vb = max(m.rect.bottom() + 1 for m in monitors)
    W, H = vr - vx, vb - vy
    if W <= 0 or H <= 0 or W * H > 80_000_000:
        return None
    out = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(QColor(monitors[0].color))
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    cache: dict[str, QImage | None] = {}
    span = next((m for m in monitors if m.position == SPAN and m.path), None)
    if span is not None:                                   # one picture across the bounding box of all monitors
        img = cache.setdefault(span.path, loader(span.path))
        if img is not None:
            p.drawImage(place(img.width(), img.height(), QRect(0, 0, W, H), SPAN), img)
    for m in monitors:
        area = m.rect.translated(-vx, -vy)
        if span is not None:
            continue
        p.fillRect(area, QColor(m.color))
        img = cache.setdefault(m.path, loader(m.path)) if m.path else None
        if img is None:
            continue
        p.save()
        p.setClipRect(area)
        if m.position == TILE:
            y = area.top()
            while y < area.bottom() + 1:
                x = area.left()
                while x < area.right() + 1:
                    p.drawImage(QPointF(x, y), img)
                    x += img.width()
                y += img.height()
        else:
            p.drawImage(place(img.width(), img.height(), area, m.position), img)
        p.restore()
    p.end()
    return Desktop(out, (vx, vy), monitors_signature(monitors))


def themes_dir() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Themes"


def transcoded_files(themes: Path | None = None) -> list[Path]:
    """The copies Windows keeps of the picture(s) on screen right now: TranscodedWallpaper, Transcoded_000, _001…"""
    t = themes or themes_dir()
    out = [t / "TranscodedWallpaper"] + [t / f"Transcoded_{i:03d}" for i in range(10)]
    return [p for p in out if p.is_file()]


def slideshow_paths(monitors: list[Monitor], slideshow: bool, themes: Path | None = None) -> list[Monitor]:
    """During a slideshow (or when the reported 'wallpaper' is a folder or missing), use Windows' copy of the picture that
    is on screen now: the per-monitor ``Transcoded_<i>`` if there is one, else ``TranscodedWallpaper``."""
    t = themes or themes_dir()
    whole = t / "TranscodedWallpaper"
    out = []
    for i, m in enumerate(monitors):
        if slideshow or (m.path and not os.path.isfile(m.path)):
            per = t / f"Transcoded_{i:03d}"
            pick = per if per.is_file() else (whole if whole.is_file() else None)
            if pick is not None:
                m = Monitor(m.rect, str(pick), m.position, m.color)
        out.append(m)
    return out


def monitors_signature(monitors: list[Monitor], themes: Path | None = None) -> tuple:
    """What must stay the same for the wallpaper to be unchanged: each monitor's picture, its file time, the layout, and
    the file times of Windows' own copies (they change on every slideshow step, even when the reported path does not)."""
    per = tuple((m.rect.getRect(), m.path, _mtime(m.path), m.position, m.color) for m in monitors)
    copies = tuple((p.name, _mtime(str(p))) for p in transcoded_files(themes)) if sys.platform == "win32" or themes else ()
    return per + copies


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path) if path else 0.0
    except OSError:
        return 0.0


# --------------------------------------------------------------------------------------------- Windows reading
def _colorref_hex(v: int) -> str:
    return "#%02X%02X%02X" % (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)


def _monitors_win32() -> list[QRect]:
    import ctypes
    from ctypes import wintypes
    rects: list[QRect] = []
    MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(_h, _dc, r, _l):
        rc = r.contents
        rects.append(QRect(rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top))
        return 1
    ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return rects


def _idesktopwallpaper() -> list[Monitor] | None:
    """Per-monitor wallpaper through the IDesktopWallpaper COM interface (raw vtable calls, no extra packages)."""
    import ctypes
    from ctypes import wintypes
    ole32 = ctypes.windll.ole32

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def guid(s: str) -> GUID:
        g = GUID()
        ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
        return g
    CLSID = guid("{C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD}")
    IID = guid("{B92B56A9-8B55-4E14-9A89-0199BBB6F93B}")
    hr = ole32.CoInitializeEx(None, 0x2)                  # apartment-threaded; S_FALSE / RPC_E_CHANGED_MODE are fine
    obj = ctypes.c_void_p()
    if ole32.CoCreateInstance(ctypes.byref(CLSID), None, 0x1 | 0x4, ctypes.byref(IID), ctypes.byref(obj)) != 0 or not obj:
        return None
    vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    HR = ctypes.HRESULT

    def method(index, *argtypes):
        return ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, *argtypes)(vtbl[index])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    get_wallpaper = method(4, wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPWSTR))
    get_path_at = method(5, ctypes.c_uint, ctypes.POINTER(wintypes.LPWSTR))
    get_count = method(6, ctypes.POINTER(ctypes.c_uint))
    get_rect = method(7, wintypes.LPCWSTR, ctypes.POINTER(wintypes.RECT))
    get_bg = method(9, ctypes.POINTER(wintypes.DWORD))
    get_pos = method(11, ctypes.POINTER(ctypes.c_int))
    get_status = method(17, ctypes.POINTER(ctypes.c_int))         # DESKTOP_SLIDESHOW_STATE: 1 enabled, 2 slideshow
    out: list[Monitor] = []
    slideshow = False
    try:
        n = ctypes.c_uint(0)
        if get_count(obj, ctypes.byref(n)) != 0:
            return None
        bg = wintypes.DWORD(0)
        color = _colorref_hex(bg.value) if get_bg(obj, ctypes.byref(bg)) == 0 else "#000000"   # noqa: colour
        pos = ctypes.c_int(FILL)
        position = pos.value if get_pos(obj, ctypes.byref(pos)) == 0 else FILL
        st = ctypes.c_int(0)
        if get_status(obj, ctypes.byref(st)) == 0:
            slideshow = bool(st.value & 2)
        for i in range(n.value):
            mid = wintypes.LPWSTR()
            if get_path_at(obj, i, ctypes.byref(mid)) != 0:
                continue
            r = wintypes.RECT()
            if get_rect(obj, mid, ctypes.byref(r)) != 0:          # S_FALSE / errors: monitor not attached
                ole32.CoTaskMemFree(mid)
                continue
            wp = wintypes.LPWSTR()
            path = ""
            if get_wallpaper(obj, mid, ctypes.byref(wp)) == 0 and wp.value:
                path = wp.value
                ole32.CoTaskMemFree(wp)
            ole32.CoTaskMemFree(mid)
            out.append(Monitor(QRect(r.left, r.top, r.right - r.left, r.bottom - r.top), path, position, color))
    finally:
        release(obj)
        if hr in (0, 1):
            ole32.CoUninitialize()
    return slideshow_paths(out, slideshow) if out else None


def _fallback_win32() -> list[Monitor] | None:
    import ctypes
    import winreg
    buf = ctypes.create_unicode_buffer(520)
    ctypes.windll.user32.SystemParametersInfoW(0x0073, 520, buf, 0)          # SPI_GETDESKWALLPAPER
    path = buf.value
    style = tile = None
    color = "#000000"    # noqa: colour (desktop colour default)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            style = winreg.QueryValueEx(k, "WallpaperStyle")[0]
            tile = winreg.QueryValueEx(k, "TileWallpaper")[0]
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Colors") as k:
            rgb = [int(x) for x in str(winreg.QueryValueEx(k, "Background")[0]).split()]
            color = "#%02X%02X%02X" % tuple(rgb[:3])
    except (OSError, ValueError, TypeError):
        pass
    if not path or not os.path.isfile(path):
        tw = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Themes" / "TranscodedWallpaper"
        path = str(tw) if tw.is_file() else ""
    rects = _monitors_win32()
    if not rects:
        return None
    position = registry_position(style, tile)
    return [Monitor(r, path, position, color) for r in rects]


def read_desktop() -> Desktop | None:
    """The current wallpaper as a composed virtual-desktop image, or None (not Windows, or nothing readable)."""
    if os.environ.get("GADAY_WALLPAPER"):                   # a picture to use instead (also used by tests and screenshots)
        img = load_image(os.environ["GADAY_WALLPAPER"])
        if img is None:
            return None
        return compose([Monitor(QRect(0, 0, img.width(), img.height()), os.environ["GADAY_WALLPAPER"], STRETCH)])
    if sys.platform != "win32":
        return None
    monitors = None
    try:
        monitors = _idesktopwallpaper()
    except Exception:
        log.debug("IDesktopWallpaper unavailable", exc_info=True)
    if not monitors or not any(m.path and os.path.isfile(m.path) for m in monitors):
        try:
            monitors = _fallback_win32() or monitors
        except Exception:
            log.debug("wallpaper fallback failed", exc_info=True)
    if not monitors:
        return None
    try:
        return compose(monitors)
    except Exception:
        log.exception("could not compose the wallpaper")
        return None


def signature() -> tuple:
    """Cheap check whether the wallpaper changed (paths, file times, monitor layout)."""
    if os.environ.get("GADAY_WALLPAPER"):
        p = os.environ["GADAY_WALLPAPER"]
        return (p, _mtime(p))
    if sys.platform != "win32":
        return ()
    try:
        ms = _idesktopwallpaper() or _fallback_win32() or []
    except Exception:
        return ()
    return monitors_signature(ms)


def client_origin_physical(widget) -> tuple[float, float] | None:
    """Physical screen position of the top-left of ``widget``'s window client area (Windows), or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT(0, 0)
        hwnd = int(widget.window().winId())
        if not ctypes.windll.user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt)):
            return None
        return float(pt.x), float(pt.y)
    except Exception:
        return None
