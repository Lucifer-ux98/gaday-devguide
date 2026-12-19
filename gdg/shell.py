"""Gaday DevGuide's window frame: the same glass as Gaday AI (app/ui): Windows' live blur behind the window, Main
background opacity and blur in %, Dark/Light, the Windows 11 title bar drawn by Gaday (caption buttons with Snap Layouts,
drag, double-click to maximise), and the Appearance popover (◐) of Gaday AI, saved in DevGuide's own settings.

Taken from app/ui/main_window.py (its glass, frame and zoom code), without Gaday AI's pages and controller, so the two
programs look and behave the same.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSlider,
    QApplication,
    QComboBox,
    QLineEdit,
    QListView,
    QMainWindow,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from app.ui import glass, theme, win_frame
from app.ui.glass import DEFAULT_TINT_PERCENT, WindowBackground, glass_tint_alpha
from app.ui.titlebar import TITLEBAR_H, CaptionButtons

from .paths import data_dir

log = logging.getLogger("gdg.shell")
MIN_W, MIN_H = 720, 480
INTERACTIVE_TYPES = (QAbstractButton, QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSlider, QComboBox, QListView)


class Settings:
    """DevGuide's settings (a JSON file), with the get_setting/set_setting calls Gaday AI's Appearance panel uses."""

    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "settings.json")
        self._lock = threading.RLock()
        try:
            self.v = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.v, dict):
                self.v = {}
        except (OSError, ValueError):
            self.v = {}

    def get_setting(self, key: str, default=None):
        return self.v.get(key, default)

    def set_setting(self, key: str, value) -> None:
        with self._lock:
            if value is None:
                self.v.pop(key, None)
            else:
                self.v[key] = value
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.v, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)


class _Shim:
    """What Gaday AI's Appearance panel needs from a controller: its settings."""

    def __init__(self, db):
        self.db = db


class GlassShell(QMainWindow):
    """A frameless, see-through window like Gaday AI's. Subclasses put their page into ``self.body`` (a WindowBackground
    filling the window) and list widgets that must stay clickable under the caption strip in ``caption_widgets``."""

    def __init__(self, settings: Settings, title: str):
        super().__init__()
        self.db = settings
        self.setWindowTitle(title)
        self.resize(1180, 780)
        self.setMinimumSize(MIN_W, MIN_H)
        self.caption_widgets: list[QWidget] = []
        self._zoom: str | None = None
        self._normal_geo = None
        self._frame = None
        self._look_pop = None
        self.apply_ui_settings()
        self._see_method, self._see_reason = glass.see_through_status()
        self._translucent = glass.STATE.glass and bool(self._see_method)
        if self._translucent:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._frame_wanted = win_frame.wanted(build=glass.windows_build(), setting="integrated")
        if self._frame_wanted:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        try:
            from app.ui.backdrop import install_popup_glass, register_main_window
            register_main_window(self)
            install_popup_glass()
        except Exception:
            log.exception("popup glass could not be installed")
        self.body = WindowBackground(mode="see_through" if self._translucent else "wallpaper")
        self.body.setObjectName("root")
        self.setCentralWidget(self.body)
        self.caption = CaptionButtons(self.body)
        self.caption.hide()
        self.caption.clicked.connect(self._caption_clicked)
        self.setStyleSheet(theme.stylesheet(glass.STATE.glass))

    # -- appearance ------------------------------------------------------------------------------------------------
    def apply_ui_settings(self) -> None:
        db = self.db
        theme.set_mode(str(db.get_setting("ui_theme", "dark")))
        theme.set_chat_font(db.get_setting(theme.CHAT_FONT_SETTING, ""), db.get_setting(theme.CHAT_SIZE_SETTING, 10))
        glass.STATE.tint_alpha = glass_tint_alpha(db.get_setting("ui_tint", DEFAULT_TINT_PERCENT))
        theme.STYLE.name = "clear"
        lo, hi = theme.CLEAR["panel_range"]
        theme.STYLE.panel = max(lo, min(hi, int(db.get_setting("ui_panel_opacity", round(theme.CLEAR["panel"] * 100))))) / 100
        from app.ui.appearance import (
            bg_blur_percent,
            box_blur_percent,
            box_px_for,
            frost_for,
        )
        theme.STYLE.frost = frost_for(bg_blur_percent(db))
        theme.STYLE.composer_blur = box_px_for(box_blur_percent(db))
        theme.STYLE.composer_shade = max(0, min(100, int(db.get_setting("ui_box_opacity",
                                                                         round(theme.CLEAR["composer_shade"] * 100))))) / 100
        theme.STYLE.dialog_shade = max(0, min(100, int(db.get_setting("ui_dialog_opacity",
                                                                       round(theme.CLEAR["veil"] * 100))))) / 100
        glass.STATE.motion = bool(db.get_setting("ui_animations", True))
        glass.STATE.animations = glass.STATE.motion and glass.system_animations_enabled()
        glass.STATE.glass = not os.environ.get("GADAY_NO_BLUR")

    def see_through_method(self) -> str:
        """Windows' plain blur (Main background blur 0 %: sharp, nothing blurred), as in Gaday AI."""
        if not self._see_method:
            return ""
        return "sharp" if str(self.db.get_setting("ui_see_method", "auto")) == "sharp" else "blur"

    def apply_see_through(self) -> bool:
        if not self._translucent:
            return False
        method = self.see_through_method()
        ok = bool(method) and glass.enable_see_through(int(self.winId()), method, theme.window_tint(glass.STATE.tint_alpha))
        glass.STATE.see_through, glass.STATE.see_method = (True, method) if ok else (False, "")
        if not ok and self.body.mode == "see_through":
            self.body.set_mode("wallpaper")
        self.body._repaint_all()
        return ok

    def apply_native_blur(self) -> None:
        """After the window is shown (it needs a real native handle)."""
        if self._translucent and not glass.STATE.see_through:
            self.apply_see_through()
        self._setup_frame()
        self.setStyleSheet(theme.stylesheet(glass.STATE.glass))
        self.update()

    def open_appearance(self, anchor: QWidget) -> None:
        """Gaday AI's Appearance popover: Main background opacity and blur, dialogs, the message box, text size and
        font, animations, Dark/Light and the language."""
        from app.ui.appearance import AppearancePanel, AppearancePopover
        if self._look_pop is None:
            panel = AppearancePanel(_Shim(self.db))
            panel.restart_btn.setText("Restart DevGuide")
            panel.restart_btn.setToolTip("Close DevGuide and open it again in the chosen language")
            panel.restart_btn.clicked.connect(self.restart_requested)
            panel.changed.connect(lambda: self._save_appearance(panel))
            panel.theme.chosen.connect(lambda v: (self.db.set_setting("ui_theme", v), self.appearance_changed()))
            panel.language.chosen.connect(lambda v: self._language_chosen(panel, v))
            panel.tint.valueChanged.connect(lambda v: self._live_tint(v))
            self._look_pop = AppearancePopover(panel, self)
        if self._look_pop.isVisible():
            self._look_pop.hide()
            return
        self._look_pop.open_at(anchor)

    def _live_tint(self, v: int) -> None:
        glass.STATE.tint_alpha = glass_tint_alpha(v)
        self.body._repaint_all()

    def _save_appearance(self, p) -> None:
        from app.ui.appearance import (
            BLUR_SETTING,
            BOX_BLUR_SETTING,
            blur_px_for,
            box_px_for,
        )
        db = self.db
        db.set_setting("ui_tint", p.tint.value())
        pct = p.bg_blur.value()                          # as Gaday AI's Settings saves it (0 % = no blur at all)
        db.set_setting(BLUR_SETTING, pct)
        db.set_setting("ui_blur_px", blur_px_for(pct))
        db.set_setting("ui_see_method", "sharp" if pct == 0 else "auto")
        db.set_setting("ui_dialog_opacity", p.dialog_opacity.value())
        db.set_setting("ui_box_opacity", p.box_opacity.value())
        db.set_setting(BOX_BLUR_SETTING, p.box_blur.value())
        db.set_setting("ui_box_blur", box_px_for(p.box_blur.value()))
        db.set_setting(theme.CHAT_SIZE_SETTING, p.chat_size.value())
        db.set_setting(theme.CHAT_FONT_SETTING, p.chat_font.currentData() or "")
        db.set_setting("ui_animations", p.anim.isChecked())
        self.appearance_changed()

    def _language_chosen(self, panel, code: str) -> None:
        from app import i18n
        if code == i18n.saved_language(self.db):
            return
        i18n.save_language(self.db, code)
        panel.lang_note.setText(i18n.tr("Restart DevGuide to use the new language."))
        panel.lang_note.show()
        panel.restart_btn.show()

    def appearance_changed(self) -> None:
        was_mode = theme.MODE
        self.apply_ui_settings()
        self.setStyleSheet(theme.stylesheet(glass.STATE.glass))
        self.body.restyle()
        if self._translucent:
            method = self.see_through_method()
            if glass.STATE.see_through and glass.STATE.see_method and glass.STATE.see_method != method:
                glass.disable_see_through(int(self.winId()), glass.STATE.see_method)
                glass.STATE.see_through = False
            self.apply_see_through()                     # the window's tint follows Main background opacity
        if theme.MODE != was_mode:
            self.theme_changed()
        self.body._repaint_all()
        for w in self.findChildren(QWidget):
            w.update()

    def theme_changed(self) -> None:
        """Dark/Light changed: subclasses refresh what they drew themselves."""

    def restart_requested(self) -> None:
        """Subclasses close and start again."""

    # -- the Windows 11 title bar ------------------------------------------------------------------------------------
    def _setup_frame(self) -> None:
        if self._frame is not None:
            return
        if self._frame_wanted:
            try:
                f = win_frame.NativeFrame(int(self.winId()), caption_h_logical=self._caption_height,
                                          interactive_at=self._interactive_at, buttons_logical=self._buttons_logical,
                                          on_button_state=self.caption.set_state, on_settings_change=self._settings_changed,
                                          min_size_logical=lambda: (self.minimumWidth(), self.minimumHeight()),
                                          zoomed=lambda: self._zoom is not None, on_zoom=self._frame_zoom,
                                          on_drag_restore=self._drag_restore)
                if f.install():
                    self._frame = f
                    self.caption.show()
                    self.place_caption()
                    return
            except Exception:
                log.exception("integrated title bar failed; using the standard one")
            self._frame_wanted = False
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, False)
            self.show()
        self.caption.hide()
        if sys.platform == "win32":
            glass.style_native_caption(int(self.winId()), theme.P["base_hi"])

    def caption_reserve(self) -> int:
        """Room the caption buttons take at the top right (0 with Windows' own title bar)."""
        return self.caption.width() if self.caption.isVisible() else 0

    def _caption_height(self) -> int:
        return TITLEBAR_H

    def _interactive_at(self, x: float, y: float) -> bool:
        w = self.childAt(QPoint(int(x), int(y)))
        while w is not None and w is not self:
            if isinstance(w, INTERACTIVE_TYPES) or w in self.caption_widgets:
                return True
            w = w.parentWidget()
        return False

    def _buttons_logical(self):
        c = self.caption
        if not c.isVisible():
            return None
        tl = c.mapTo(self, QPoint(0, 0))
        return (tl.x(), tl.y(), c.width(), c.height())

    def _settings_changed(self, wparam: int) -> None:
        if wparam in (win_frame.SPI_SETDESKWALLPAPER, -1):
            self.body._sig = None
            self.body.check_wallpaper()

    def place_caption(self) -> None:
        self.caption.move(self.width() - self.caption.width(), 0)
        self.caption.raise_()
        self.body.clear_rect = (QRect(self.body.width() - self.caption_reserve(), 0, self.caption_reserve(), TITLEBAR_H)
                                if self.caption_reserve() else None)

    def _caption_clicked(self, name: str) -> None:
        if name == "min":
            self.showMinimized()
        elif name == "max":
            self.toggle_maximized()
        elif name == "close":
            self.close()

    def _own_frame(self) -> bool:
        return self._frame is not None and bool(getattr(self._frame, "active", False))

    def zoom(self, kind: str = "max") -> None:
        scr = self.screen() or QApplication.primaryScreen()
        if scr is None:
            return
        if self._zoom is None:
            self._normal_geo = self.normalGeometry() if (self.isMaximized() or self.isFullScreen()) else self.geometry()
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        self._zoom = kind
        target = scr.geometry() if kind == "full" else scr.availableGeometry()
        self.setMinimumSize(min(MIN_W, target.width()), min(MIN_H, target.height()))
        self.setGeometry(target)
        self._zoom_changed()

    def unzoom(self) -> None:
        if self._zoom is None:
            return
        self._zoom = None
        self.setMinimumSize(MIN_W, MIN_H)
        if self._normal_geo is not None and self._normal_geo.isValid():
            self.setGeometry(self._normal_geo)
        self._zoom_changed()

    def _zoom_changed(self) -> None:
        self.caption.set_maximized(self._zoom is not None or self.isMaximized())
        if self._own_frame():
            try:
                self._frame.api.set_corners(self._frame.hwnd, self._zoom is None)
            except Exception:
                pass
        self.place_caption()

    def _frame_zoom(self, what: str) -> bool:
        if what == "restore" or self._zoom is not None:
            self.unzoom()
        else:
            self.zoom("max")
        return True

    def _drag_restore(self, x: int, y: int) -> None:
        g = self.geometry()
        dpr = self.devicePixelRatioF() or 1.0
        lx, ly = x / dpr, y / dpr
        frac = (lx - g.x()) / max(1, g.width())
        self.unzoom()
        n = self.geometry()
        self.move(int(lx - frac * n.width()), int(max(0, ly - min(ly - g.y(), 20))))

    def toggle_maximized(self) -> None:
        if self._own_frame():
            self.unzoom() if self._zoom else self.zoom("max")
        else:
            self.showNormal() if self.isMaximized() else self.showMaximized()

    def toggle_full_screen(self) -> None:
        if self._own_frame():
            self.unzoom() if self._zoom == "full" else self.zoom("full")
        else:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # -- events ----------------------------------------------------------------------------------------------------
    def showEvent(self, e):
        first = not getattr(self, "_shown", False)
        super().showEvent(e)
        if first:
            self._shown = True
            QTimer.singleShot(0, self.apply_native_blur)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place_caption()

    def moveEvent(self, e):
        super().moveEvent(e)
        self.body.window_moved()

    def nativeEvent(self, event_type, message):
        f = self._frame
        if f is not None and event_type == b"windows_generic_MSG":
            try:
                mid, wp, lp, addr = win_frame.message_from_qt(message)
                r = f.handle(mid, wp, lp, addr)
                if r is not None:
                    return r
            except Exception:
                log.exception("title bar message handling failed")
        return super().nativeEvent(event_type, message)
