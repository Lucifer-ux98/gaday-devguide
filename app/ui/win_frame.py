"""Windows 11 edge-to-edge title bar that keeps native window behaviour (no standard title strip, no acrylic needed).

How it works:

* Qt is told the window is frameless (``Qt.FramelessWindowHint``) so its geometry maths assume no frame, then the native
  styles ``WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX`` are put back, so Windows still treats
  it as a normal window: Snap, Aero Snap, the system menu (Alt+Space, right-click on the title strip), minimise/maximise
  animations, the native shadow and rounded corners keep working.
* ``WM_NCCALCSIZE`` makes the whole window client area (when maximised, inset by the frame thickness, because Windows
  pushes maximised windows past the monitor edge by that much).
* The minimise / maximise / close buttons are drawn by Gaday in the top-right corner (Windows 11 sizes and colours), and
  ``WM_NCHITTEST`` reports them as HTMINBUTTON / HTMAXBUTTON / HTCLOSE. Reporting HTMAXBUTTON is what makes Windows 11 open
  the **Snap Layouts** flyout when the pointer rests on maximise. Because those areas are non-client, their hover, press
  and click arrive as WM_NCMOUSEMOVE / WM_NCLBUTTONDOWN / WM_NCLBUTTONUP / WM_NCMOUSELEAVE; they are handled here
  (consumed, so Windows does not draw its classic buttons) and the action is sent as the normal WM_SYSCOMMAND
  (SC_MINIMIZE / SC_MAXIMIZE / SC_RESTORE / SC_CLOSE), which keeps the native animations.
* Elsewhere: resize edges (inside the client area, sized from the system metrics for the window's DPI), HTCAPTION for empty
  parts of the title strip (drag, double-click to maximise, right-click for the system menu), HTCLIENT for our controls.

Earlier versions used the DWM-drawn buttons, which need the acrylic backdrop; that is why the standard title bar appeared
on PCs where acrylic was not available. This version does not depend on it. Windows 11 (build 22000+) only; the user can
choose the standard title bar in Settings. Every Win32 call is guarded; on any failure the window goes back to the standard
frame. The geometry, hit-test and button state rules are pure and unit-tested; the Win32 glue could not be run in the
build environment (Linux) and needs the manual checklist in docs/WINDOWS_TITLEBAR.md.
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger("gaday.frame")

# --------------------------------------------------------------------------------------------- Win32 constants
WM_NCCALCSIZE = 0x0083
WM_GETMINMAXINFO = 0x0024
WM_NCHITTEST = 0x0084
WM_NCRBUTTONUP = 0x00A5
WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK = 0x00A0, 0x00A1, 0x00A2, 0x00A3
WM_NCMOUSELEAVE, WM_LBUTTONUP, WM_SYSCOMMAND = 0x02A2, 0x0202, 0x0112
WM_MOUSEMOVE = 0x0200
WM_SETTINGCHANGE, WM_DISPLAYCHANGE = 0x001A, 0x007E
SPI_SETDESKWALLPAPER = 0x0014
SC_MINIMIZE, SC_MAXIMIZE, SC_RESTORE, SC_CLOSE = 0xF020, 0xF030, 0xF120, 0xF060
WM_DPICHANGED = 0x02E0
WM_SIZE = 0x0005

HTCLIENT, HTCAPTION, HTSYSMENU = 1, 2, 3
HTMINBUTTON, HTMAXBUTTON = 8, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT, HTCLOSE = 15, 16, 17, 20
HT_NAMES = {HTCLIENT: "client", HTCAPTION: "caption", HTMINBUTTON: "min", HTMAXBUTTON: "max", HTCLOSE: "close",
            HTLEFT: "left", HTRIGHT: "right", HTTOP: "top", HTTOPLEFT: "topleft", HTTOPRIGHT: "topright",
            HTBOTTOM: "bottom", HTBOTTOMLEFT: "bottomleft", HTBOTTOMRIGHT: "bottomright"}

WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00080000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
GWL_STYLE = -16
SWP_FRAMECHANGED, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0020, 0x0002, 0x0001, 0x0004, 0x0010
SM_CXSIZEFRAME, SM_CYSIZEFRAME, SM_CXPADDEDBORDER = 32, 33, 92
DWMWA_CAPTION_BUTTON_BOUNDS = 5


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint), ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t), ("time", ctypes.c_ulong), ("pt", POINT)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [("ptReserved", POINT), ("ptMaxSize", POINT), ("ptMaxPosition", POINT), ("ptMinTrackSize", POINT),
                ("ptMaxTrackSize", POINT)]


class NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", RECT * 3), ("lppos", ctypes.c_void_p)]


# ------------------------------------------------------------------------------------------- pure geometry rules
@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


def client_rect(window: Rect, maximized: bool, frame_x: int, frame_y: int, work: Rect | None = None,
                autohide: frozenset[str] = frozenset()) -> Rect:
    """WM_NCCALCSIZE result. Normal: the whole window is client area (resize edges are hit-tested inside it, so the native
    shadow and snapping stay). Maximised: exactly the monitor's work area (0.23). Before, the window was inset by the
    frame size on the assumption that Windows had pushed it that far past every edge; but Qt places a frameless window
    on the work area itself, so the inset left a gap of ~8 px all round and maximise did not fill the screen. Edges with
    an auto-hide taskbar keep a 2 px strip so the taskbar can still appear."""
    if not maximized:
        return window
    if work is None:
        return Rect(window.left + frame_x, window.top + frame_y, window.right - frame_x, window.bottom - frame_y)
    c = Rect(max(window.left, work.left), max(window.top, work.top), min(window.right, work.right), min(window.bottom, work.bottom))
    return Rect(c.left + (2 if "left" in autohide else 0), c.top + (2 if "top" in autohide else 0),
                c.right - (2 if "right" in autohide else 0), c.bottom - (2 if "bottom" in autohide else 0))


def hit_test(x: int, y: int, width: int, height: int, *, maximized: bool, border: int, caption_h: int,
             buttons: Rect | None, interactive: Callable[[int, int], bool]) -> int:
    """Classify a point in window-local *physical* pixels (after DwmDefWindowProc declined it).

    ``border``: resize band thickness for this DPI. ``caption_h``: height of the title strip. ``buttons``: the DWM caption
    button rectangle (also caption-button territory if DWM did not claim the point). ``interactive``: whether one of our
    controls sits at the point (those must stay clickable inside the title strip)."""
    if buttons is not None and buttons.contains(x, y) and (maximized or (y >= min(border, 4) and x < width - min(border, 4))):
        # our caption buttons; only a thin band at the very top / right edge still resizes (like native Windows 11)
        third = max(1, buttons.width // 3)
        i = min(2, (x - buttons.left) // third)
        return (HTMINBUTTON, HTMAXBUTTON, HTCLOSE)[i]
    if not maximized:                       # a maximised window cannot be resized from its edges
        top, bottom = y < border, y >= height - border
        left, right = x < border, x >= width - border
        corner = border * 2                 # a slightly larger grab area at the corners, like native frames
        if top and left or (y < corner and x < border) or (x < corner and y < border):
            return HTTOPLEFT
        if top and right or (y < corner and x >= width - border) or (x >= width - corner and y < border):
            return HTTOPRIGHT
        if bottom and left or (y >= height - corner and x < border):
            return HTBOTTOMLEFT
        if bottom and right or (y >= height - corner and x >= width - border):
            return HTBOTTOMRIGHT
        if top:
            return HTTOP
        if bottom:
            return HTBOTTOM
        if left:
            return HTLEFT
        if right:
            return HTRIGHT
    if buttons is not None and buttons.contains(x, y):
        # DwmDefWindowProc normally answers here. If it did not (e.g. during a DPI change), split the rectangle into three
        # equal buttons so a click still minimises / maximises / closes instead of falling through to the app.
        third = max(1, buttons.width // 3)
        i = min(2, (x - buttons.left) // third)
        return (HTMINBUTTON, HTMAXBUTTON, HTCLOSE)[i]
    if y < caption_h and not interactive(x, y):
        return HTCAPTION
    return HTCLIENT


def resize_border(frame: int, padded: int) -> int:
    """Native resize band: SM_CXSIZEFRAME + SM_CXPADDEDBORDER at the window's DPI (8 px at 100 %, 16 at 200 %)."""
    return max(4, int(frame) + int(padded))


def caption_reserve(bounds: Rect | None, window_width_phys: int, dpr: float, *, gap_logical: int = 8) -> int:
    """Logical pixels the title strip must keep free at its right end so no control overlaps the caption buttons."""
    if bounds is None or bounds.width <= 0:
        return 0
    phys = max(0, window_width_phys - bounds.left)
    return int(round(phys / max(dpr, 0.5))) + gap_logical


def wanted(*, platform: str = sys.platform, build: int | None, setting: str, env: dict | None = None, blur_active: bool | None = None) -> bool:
    """Whether to use the integrated title bar: Windows 11 (build 22000+), the user's setting not 'standard', and no
    GADAY_STANDARD_TITLEBAR override. It does not depend on acrylic (``blur_active`` is accepted and ignored)."""
    env = os.environ if env is None else env
    return platform == "win32" and (build or 0) >= 22000 and setting != "standard" and not env.get("GADAY_STANDARD_TITLEBAR")


BUTTON_OF = {HTMINBUTTON: "min", HTMAXBUTTON: "max", HTCLOSE: "close"}


class ButtonTracker:
    """Hover / press / click of our caption buttons from the non-client mouse messages (pure, unit-tested)."""

    def __init__(self, on_state: Callable[[str | None, str | None], None], on_click: Callable[[str], None]):
        self.hover: str | None = None
        self.pressed: str | None = None
        self.on_state = on_state
        self.on_click = on_click

    def _emit(self) -> None:
        self.on_state(self.hover, self.pressed)

    def message(self, msg: int, hit: int) -> bool:
        """Returns True if the message must be consumed (not passed to Windows)."""
        b = BUTTON_OF.get(hit)
        if msg == WM_NCMOUSEMOVE:
            if b != self.hover:
                self.hover = b
                self._emit()
            return False
        if msg == WM_NCMOUSELEAVE:
            if self.hover or self.pressed:
                self.hover, self.pressed = None, None
                self._emit()
            return False
        if msg == WM_LBUTTONUP:
            if self.pressed:
                self.pressed = None
                self._emit()
            return False
        if msg in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK) and b:
            self.pressed = b
            self._emit()
            return True
        if msg == WM_NCLBUTTONUP and b:
            fire = self.pressed == b
            self.pressed = None
            self._emit()
            if fire:
                self.on_click(b)
            return True
        return False


# ---------------------------------------------------------------------------------------------------- Win32 glue
class Win32:
    """The handful of Win32/DWM calls the frame needs. Replaced by a fake in tests."""

    def __init__(self):
        self.user32 = ctypes.windll.user32            # type: ignore[attr-defined]
        self.dwm = ctypes.windll.dwmapi               # type: ignore[attr-defined]
        self.user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        self.dwm.DwmDefWindowProc.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
                                              ctypes.POINTER(ctypes.c_ssize_t)]

    def dpi(self, hwnd) -> int:
        try:
            return int(self.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))) or 96
        except Exception:
            return 96

    def metric(self, index: int, dpi: int) -> int:
        try:
            return int(self.user32.GetSystemMetricsForDpi(index, dpi))
        except Exception:
            return int(self.user32.GetSystemMetrics(index))

    def is_maximized(self, hwnd) -> bool:
        return bool(self.user32.IsZoomed(ctypes.c_void_p(hwnd)))

    def window_rect(self, hwnd) -> Rect:
        r = RECT()
        self.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
        return Rect(r.left, r.top, r.right, r.bottom)

    def dwm_def_window_proc(self, hwnd, msg, wparam, lparam) -> int | None:
        res = ctypes.c_ssize_t(0)
        if self.dwm.DwmDefWindowProc(ctypes.c_void_p(hwnd), msg, wparam, lparam, ctypes.byref(res)):
            return int(res.value)
        return None

    def caption_button_bounds(self, hwnd) -> Rect | None:
        r = RECT()
        if self.dwm.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), DWMWA_CAPTION_BUTTON_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            return None
        rect = Rect(r.left, r.top, r.right, r.bottom)
        return rect if rect.width > 0 and rect.height > 0 else None

    def track_nc_leave(self, hwnd) -> None:
        class TRACKMOUSEEVENT(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32), ("hwndTrack", ctypes.c_void_p), ("dwHoverTime", ctypes.c_uint32)]
        t = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), 0x00000002 | 0x00000010, ctypes.c_void_p(hwnd), 0)   # TME_LEAVE | TME_NONCLIENT
        self.user32.TrackMouseEvent(ctypes.byref(t))

    def syscommand(self, hwnd, cmd: int) -> None:
        self.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_SYSCOMMAND, cmd, 0)

    def set_round_corners(self, hwnd) -> None:
        try:
            v = ctypes.c_int(2)                                    # DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND
            self.dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(v), ctypes.sizeof(v))
            n = ctypes.c_int(0xFFFFFFFE - (1 << 32))               # DWMWA_BORDER_COLOR = DWMWA_COLOR_NONE: no 1 px border
            self.dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 34, ctypes.byref(n), ctypes.sizeof(n))
        except Exception:
            pass

    def set_corners(self, hwnd, rounded: bool) -> None:
        try:
            v = ctypes.c_int(2 if rounded else 1)                  # DWMWCP_ROUND / DWMWCP_DONOTROUND (zoomed: square)
            self.dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(v), ctypes.sizeof(v))
        except Exception:
            pass

    def left_button_down(self) -> bool:
        return bool(self.user32.GetKeyState(0x01) & 0x8000)        # VK_LBUTTON

    def cursor(self) -> tuple[int, int]:
        class POINT_(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        p = POINT_()
        self.user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def start_move(self, hwnd) -> None:
        """Hand the drag that is under way to Windows' own move loop (SC_MOVE | HTCAPTION)."""
        self.user32.ReleaseCapture()
        self.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_SYSCOMMAND, 0xF012, 0)

    def monitor_work(self, hwnd) -> tuple[Rect, Rect] | None:
        """(monitor, work area) of the monitor the window is on, in screen pixels."""
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", ctypes.c_uint32)]
        try:
            self.user32.MonitorFromWindow.restype = ctypes.c_void_p
            mon = self.user32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)        # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFO(ctypes.sizeof(MONITORINFO))
            if not mon or not self.user32.GetMonitorInfoW(ctypes.c_void_p(mon), ctypes.byref(mi)):
                return None
            m, w = mi.rcMonitor, mi.rcWork
            return Rect(m.left, m.top, m.right, m.bottom), Rect(w.left, w.top, w.right, w.bottom)
        except Exception:
            return None

    def autohide_edges(self, monitor: Rect) -> frozenset[str]:
        """Edges of this monitor with an auto-hide taskbar (a maximised window leaves it a 2 px strip to appear from)."""
        class APPBARDATA(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint32), ("hWnd", ctypes.c_void_p), ("uCallbackMessage", ctypes.c_uint32),
                        ("uEdge", ctypes.c_uint32), ("rc", RECT), ("lParam", ctypes.c_ssize_t)]
        out = set()
        try:
            shell = ctypes.windll.shell32                           # type: ignore[attr-defined]
            shell.SHAppBarMessage.restype = ctypes.c_size_t
            for edge, name in enumerate(("left", "top", "right", "bottom")):
                d = APPBARDATA(ctypes.sizeof(APPBARDATA))
                d.uEdge = edge
                d.rc = RECT(monitor.left, monitor.top, monitor.right, monitor.bottom)
                if shell.SHAppBarMessage(0x0000000B, ctypes.byref(d)):                # ABM_GETAUTOHIDEBAREX
                    out.add(name)
        except Exception:
            pass
        return frozenset(out)

    def restore_native_styles(self, hwnd) -> bool:
        h = ctypes.c_void_p(hwnd)
        style = self.user32.GetWindowLongPtrW(h, GWL_STYLE)
        want = style | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
        self.user32.SetWindowLongPtrW(h, GWL_STYLE, want)
        return bool(self.user32.SetWindowPos(h, None, 0, 0, 0, 0,
                                             SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE))


def _signed_lo_hi(lparam: int) -> tuple[int, int]:
    x = lparam & 0xFFFF
    y = (lparam >> 16) & 0xFFFF
    return (x - 0x10000 if x & 0x8000 else x), (y - 0x10000 if y & 0x8000 else y)


class NativeFrame:
    """Handles the non-client messages for one top-level window. From the Qt side: ``caption_h_logical`` (title strip
    height), ``interactive_at`` ("is one of our controls under this logical point"), ``buttons_logical`` (our caption
    buttons' rectangle in logical client coordinates, or None), ``on_button_state(hover, pressed)`` and
    ``on_button_click(name)``."""

    def __init__(self, hwnd: int, *, caption_h_logical: Callable[[], int], interactive_at: Callable[[float, float], bool],
                 buttons_logical: Callable[[], tuple[float, float, float, float] | None] = lambda: None,
                 on_button_state: Callable[[str | None, str | None], None] = lambda h, p: None,
                 on_button_click: Callable[[str], None] | None = None, on_settings_change: Callable[[int], None] = lambda w: None,
                 api=None, min_size_logical: Callable[[], tuple[int, int]] | None = None,
                 zoomed: Callable[[], bool] | None = None, on_zoom: Callable[[str], bool] | None = None,
                 on_drag_restore: Callable[[int, int], None] | None = None):
        self.hwnd = hwnd
        self.min_size_logical = min_size_logical
        # 0.24: Gaday maximises itself ("zoom": the window is simply made as big as the work area). Windows' own
        # maximise does not mix with a translucent frameless window: Qt repaints such a window at the size it believes
        # the window has, so a maximised one showed Gaday in its old size and see-through glass round it.
        self.zoomed = zoomed or (lambda: False)
        self.on_zoom = on_zoom                 # on_zoom("toggle" | "restore") -> handled
        self.on_drag_restore = on_drag_restore  # (cursor x, cursor y): restore under the cursor at the start of a drag
        self._zoom_press: tuple[int, int] | None = None
        self._client_off: tuple[int, int] | None = None     # client area's offset in the window, from WM_NCCALCSIZE
        self.api = api or Win32()
        self.caption_h_logical = caption_h_logical
        self.interactive_at = interactive_at
        self.buttons_logical = buttons_logical
        self.on_settings_change = on_settings_change
        self.buttons = ButtonTracker(on_button_state, on_button_click or self._click)
        self.active = False
        self._tracking = False

    def install(self) -> bool:
        try:
            ok = self.api.restore_native_styles(self.hwnd)
        except Exception:
            log.exception("could not restore native window styles")
            return False
        self.active = bool(ok)
        if self.active:
            try:
                self.api.set_round_corners(self.hwnd)
            except Exception:
                pass
        return self.active

    def _click(self, name: str) -> None:
        cmd = {"min": SC_MINIMIZE, "close": SC_CLOSE}.get(name)
        if name == "max":
            cmd = SC_RESTORE if self.api.is_maximized(self.hwnd) else SC_MAXIMIZE
        if cmd:
            self.api.syscommand(self.hwnd, cmd)

    # -- helpers --------------------------------------------------------------------------------------------------
    def _dpr(self) -> float:
        return self.api.dpi(self.hwnd) / 96.0

    def _frame(self) -> tuple[int, int, int]:
        dpi = self.api.dpi(self.hwnd)
        pad = self.api.metric(SM_CXPADDEDBORDER, dpi)
        return self.api.metric(SM_CXSIZEFRAME, dpi) + pad, self.api.metric(SM_CYSIZEFRAME, dpi) + pad, pad

    def _offset(self, maximized: bool, fx: int, fy: int) -> tuple[int, int]:
        """Where the client area starts inside the window rect: what WM_NCCALCSIZE last decided when maximised."""
        if not maximized:
            return 0, 0
        return self._client_off if self._client_off is not None else (fx, fy)

    def buttons_physical(self, maximized: bool, fx: int, fy: int) -> Rect | None:
        """Our caption buttons in window-local physical pixels."""
        b = self.buttons_logical()
        if not b:
            return None
        d = self._dpr()
        ox, oy = self._offset(maximized, fx, fy)
        x, y, w, h = b
        return Rect(int(round(x * d)) + ox, int(round(y * d)) + oy, int(round((x + w) * d)) + ox, int(round((y + h) * d)) + oy)

    # -- message handling -------------------------------------------------------------------------------------------
    def handle(self, message: int, wparam: int, lparam: int, msg_ptr: int | None = None) -> tuple[bool, int] | None:
        """Return (True, result) to consume the message, or None to let Qt/Windows handle it."""
        if message == WM_SETTINGCHANGE or message == WM_DISPLAYCHANGE:
            try:
                self.on_settings_change(wparam if message == WM_SETTINGCHANGE else -1)
            except Exception:
                log.exception("settings change callback failed")
            return None
        if not self.active:
            return None
        if message == WM_NCCALCSIZE and wparam:
            if msg_ptr is None:
                return None
            params = NCCALCSIZE_PARAMS.from_address(lparam)
            r = params.rgrc[0]
            fx, fy, _ = self._frame()
            maximized = self.api.is_maximized(self.hwnd)
            work, autohide = None, frozenset()
            if maximized:
                mw = getattr(self.api, "monitor_work", lambda h: None)(self.hwnd)
                if mw is not None:
                    work = mw[1]
                    autohide = getattr(self.api, "autohide_edges", lambda m: frozenset())(mw[0])
            w = Rect(r.left, r.top, r.right, r.bottom)
            c = client_rect(w, maximized, fx, fy, work, autohide)
            self._client_off = (c.left - w.left, c.top - w.top) if maximized else (0, 0)
            r.left, r.top, r.right, r.bottom = c.left, c.top, c.right, c.bottom
            return True, 0
        if message == WM_GETMINMAXINFO and self.min_size_logical is not None:
            # Windows' own maximise geometry (the window a frame-width past each edge), not Qt's frameless one
            mw = getattr(self.api, "monitor_work", lambda h: None)(self.hwnd)
            if mw is not None and lparam:
                mon, work = mw
                fx, fy, _ = self._frame()
                mmi = MINMAXINFO.from_address(lparam)
                mmi.ptMaxPosition.x, mmi.ptMaxPosition.y = work.left - mon.left - fx, work.top - mon.top - fy
                mmi.ptMaxSize.x, mmi.ptMaxSize.y = work.width + 2 * fx, work.height + 2 * fy
                d = self._dpr()
                mw_, mh_ = self.min_size_logical()
                mmi.ptMinTrackSize.x, mmi.ptMinTrackSize.y = int(round(mw_ * d)), int(round(mh_ * d))
                return True, 0
        if message == WM_SYSCOMMAND and self.on_zoom is not None:
            cmd = int(wparam) & 0xFFF0
            if cmd == SC_MAXIMIZE and self.on_zoom("toggle"):          # maximise button, double-click, system menu
                return True, 0
            if cmd == SC_RESTORE and self.zoomed() and self.on_zoom("restore"):
                return True, 0
            return None
        if message == WM_NCHITTEST:
            return True, self.hit(lparam, wparam)
        if self.on_zoom is not None and self.zoomed():
            # dragging a zoomed window by its title strip restores it under the pointer, then Windows moves it
            if message == WM_NCLBUTTONDOWN and int(wparam) == HTCAPTION:
                self._zoom_press = _signed_lo_hi(lparam)
                return True, 0
            if message in (WM_NCMOUSEMOVE, WM_MOUSEMOVE) and self._zoom_press is not None:
                if not self.api.left_button_down():
                    self._zoom_press = None
                else:
                    x, y = self.api.cursor()
                    px, py = self._zoom_press
                    if abs(x - px) + abs(y - py) >= 6:
                        self._zoom_press = None
                        if self.on_drag_restore is not None:
                            self.on_drag_restore(x, y)
                        self.api.start_move(self.hwnd)
                        return True, 0
            if message in (WM_NCLBUTTONUP, WM_LBUTTONUP):
                self._zoom_press = None
        if message in (WM_NCMOUSEMOVE, WM_NCMOUSELEAVE, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK, WM_LBUTTONUP):
            if message == WM_NCMOUSELEAVE:
                self._tracking = False
            elif message == WM_NCMOUSEMOVE and not self._tracking:
                try:
                    self.api.track_nc_leave(self.hwnd)
                    self._tracking = True
                except Exception:
                    pass
            if self.buttons.message(message, int(wparam)):
                return True, 0
        return None

    def hit(self, lparam: int, wparam: int = 0) -> int:
        sx, sy = _signed_lo_hi(lparam)
        wr = self.api.window_rect(self.hwnd)
        x, y = sx - wr.left, sy - wr.top
        dpr = self._dpr()
        maximized = self.api.is_maximized(self.hwnd)
        fx, fy, pad = self._frame()
        left_inset, top_inset = self._offset(maximized, fx, fy)
        buttons = self.buttons_physical(maximized, fx, fy)
        return hit_test(x, y, wr.width, wr.height, maximized=maximized or self.zoomed(), border=resize_border(fx - pad, pad),
                        caption_h=int(round(self.caption_h_logical() * dpr)) + top_inset, buttons=buttons,
                        interactive=lambda px, py: self.interactive_at((px - left_inset) / dpr, (py - top_inset) / dpr))


def message_from_qt(message) -> tuple[int, int, int, int]:
    """(message id, wParam, lParam, address) from the pointer Qt passes to QWidget.nativeEvent on Windows."""
    addr = int(message)
    m = MSG.from_address(addr)
    return int(m.message), int(m.wParam), int(m.lParam), addr
