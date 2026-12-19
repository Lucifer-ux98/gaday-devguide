"""0.70.5: Appearance as a popover from the top bar (the ◐ button), as the owner showed in a screenshot.

Main background opacity, Main background blur (in %: 0 = no blur at all; above 0 Windows blurs everything behind the
window live, and higher adds frost), Dialog & menu opacity, the message box, Animations, Theme (Dark / Light) and
Language (English / Русский / 한국어). The same controls used to be a section of Settings; Settings now has a button to
open this popover. Settings → Appearance's attribute names are kept on SettingsView (aliases) for the code that uses them.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QPushButton, QSlider, QVBoxLayout, QWidget)

from . import theme
from .widgets import label, set_prop

BLUR_SETTING = "ui_bg_blur"            # Main background blur, 0–100 %
BOX_BLUR_SETTING = "ui_box_blur_pct"   # Message box blur, 0–100 %


def bg_blur_percent(db) -> int:
    """The saved Main background blur in %, carried over from 0.70.4's settings the first time."""
    v = db.get_setting(BLUR_SETTING, None)
    if v is None:
        if str(db.get_setting("ui_see_method", "auto")) == "sharp":
            v = 0
        else:
            lo, hi = theme.CLEAR["blur_range"]
            px = int(db.get_setting("ui_blur_px", theme.CLEAR["blur"]))
            v = max(1, round((px - lo) * 100 / max(1, hi - lo)))
    return max(0, min(100, int(v)))


def box_blur_percent(db) -> int:
    v = db.get_setting(BOX_BLUR_SETTING, None)
    if v is None:
        lo, hi = theme.CLEAR["composer_blur_range"]
        px = int(db.get_setting("ui_box_blur", theme.CLEAR["composer_blur"]))
        v = round((px - lo) * 100 / max(1, hi - lo))
    return max(0, min(100, int(v)))


def blur_px_for(percent: int) -> int:
    """Gaday's own glass (menus, cards) follows the main blur: 0 % → clear, 100 % → the strongest."""
    lo, hi = theme.CLEAR["blur_range"]
    return round(lo + (hi - lo) * max(0, min(100, percent)) / 100)


def box_px_for(percent: int) -> int:
    lo, hi = theme.CLEAR["composer_blur_range"]
    return round(lo + (hi - lo) * max(0, min(100, percent)) / 100)


def frost_for(percent: int) -> float:
    """How much frost is laid over Windows' live blur (its own strength cannot be changed): none up to 60 % (Gaday's look
    until 0.70.4 was 60 %), then more up to 100 %, where what is behind becomes only colour and light."""
    return max(0.0, (max(0, min(100, percent)) - 60) / 40)


class Segmented(QFrame):
    """Two or three choices side by side, one active (Dark | Light; English | Русский | 한국어)."""
    chosen = Signal(str)

    def __init__(self, choices: list[tuple[str, str]], value: str, parent=None, skip_translation: bool = False):
        super().__init__(parent)
        self.setObjectName("segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}
        for v, text in choices:
            b = QPushButton(text)
            b.setProperty("kind", "segment")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAccessibleName(text)
            if skip_translation:
                from app import i18n
                i18n.skip(b)
            b.clicked.connect(lambda _=False, v=v: self.set_value(v, emit=True))
            lay.addWidget(b)
            self.buttons[v] = b
        self.set_value(value)

    # QComboBox-like names, for code and tests written for the old Theme list
    def findData(self, v: str) -> int:                       # noqa: N802
        return list(self.buttons).index(v) if v in self.buttons else -1

    def setCurrentIndex(self, i: int) -> None:               # noqa: N802
        keys = list(self.buttons)
        if 0 <= i < len(keys):
            self.set_value(keys[i], emit=True)

    def currentData(self) -> str:                            # noqa: N802
        return self.value()

    def value(self) -> str:
        return next((v for v, b in self.buttons.items() if b.property("active") == "true"), "")

    def set_value(self, v: str, emit: bool = False) -> None:
        for k, b in self.buttons.items():
            set_prop(b, "active", "true" if k == v else "false")
        if emit:
            self.chosen.emit(v)


class AppearancePanel(QWidget):
    """The controls (also used by tests through SettingsView's old names)."""
    changed = Signal()                 # a slider was released or a choice made: save and apply

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        from .glass import DEFAULT_TINT_PERCENT, TINT_RANGE
        db = controller.db
        self.ctl = controller
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(4)
        lay.addWidget(label("Appearance", "h2"))

        def slider(text, rng, value, hint, unit=" %", live=None):
            head = QHBoxLayout()
            name = label(text)
            f = name.font()
            f.setBold(True)
            name.setFont(f)
            head.addWidget(name, 1)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(*rng)
            sl.setValue(int(value))
            sl.setAccessibleName(text)
            sl.setToolTip(hint)
            val = label(f"{sl.value()}{unit}", "muted")
            sl.valueChanged.connect(lambda v: val.setText(f"{v}{unit}"))
            if live is not None:
                sl.valueChanged.connect(live)
            sl.sliderReleased.connect(self.changed.emit)
            head.addWidget(val)
            lay.addSpacing(8)
            lay.addLayout(head)
            lay.addWidget(sl)
            if hint:
                lay.addWidget(label(hint, "faint", wrap=True))
            return sl, val

        self.tint, self.tint_value = slider(
            "Main background opacity", TINT_RANGE, db.get_setting("ui_tint", DEFAULT_TINT_PERCENT),
            "Workspace and sidebar background only. 0 %: everything behind Gaday shows; 100 %: solid.")
        self.bg_blur, self.bg_blur_value = slider(
            "Main background blur", (0, 100), bg_blur_percent(db),
            "0 % = no blur. Above 0 %: live blur of everything behind the window; higher = more frosted.")
        self.dialog_opacity, self.dialog_opacity_value = slider(
            "Dialog & menu opacity", (0, 100), db.get_setting("ui_dialog_opacity", round(theme.CLEAR["veil"] * 100)),
            "Modals, step inspectors, popovers and menus.")
        self.box_opacity, self.box_opacity_value = slider(
            "Message box opacity", (0, 100), db.get_setting("ui_box_opacity", round(theme.CLEAR["composer_shade"] * 100)),
            "")
        self.box_blur, self.box_blur_value = slider(
            "Message box blur", (0, 100), box_blur_percent(db), "How much the messages under the message box are blurred.")
        # 0.78: the conversation's text
        line0 = QFrame()
        line0.setFrameShape(QFrame.Shape.HLine)
        lay.addSpacing(8)
        lay.addWidget(line0)
        self.chat_size, self.chat_size_value = slider(
            "Text size in conversations", theme.CHAT_SIZE_RANGE, db.get_setting(theme.CHAT_SIZE_SETTING, 10),
            "", unit=" pt")
        row = QHBoxLayout()
        row.addWidget(label("Font"), 1)
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QComboBox
        self.chat_font = QComboBox()
        self.chat_font.setAccessibleName("Font")
        self.chat_font.addItem("Gaday's font (Segoe UI)", "")
        for fam in sorted({f for f in QFontDatabase.families() if not f.startswith("@")}, key=str.lower):
            self.chat_font.addItem(fam, fam)
        from ..i18n import skip as i18n_skip
        i18n_skip(self.chat_font)
        cur = str(db.get_setting(theme.CHAT_FONT_SETTING, "") or "")
        self.chat_font.setCurrentIndex(max(0, self.chat_font.findData(cur)))
        self.chat_font.setMaxVisibleItems(16)
        self.chat_font.activated.connect(lambda _i: self.changed.emit())
        row.addWidget(self.chat_font, 2)
        lay.addSpacing(6)
        lay.addLayout(row)
        lay.addWidget(label("For your messages and Gaday's answers.", "faint", wrap=True))
        from .responsive import WrapCheckBox
        self.anim = WrapCheckBox("Animations")
        self.anim.setChecked(bool(db.get_setting("ui_animations", True)))
        self.anim.toggled.connect(lambda _on: self.changed.emit())
        lay.addSpacing(6)
        lay.addWidget(self.anim)
        self.blur_note = label("", "faint", wrap=True)
        self.blur_note.hide()
        lay.addWidget(self.blur_note)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        lay.addSpacing(8)
        lay.addWidget(line)
        row = QHBoxLayout()
        row.addWidget(label("Theme"), 1)
        self.theme = Segmented([("dark", "Dark"), ("light", "Light")], str(db.get_setting("ui_theme", "dark")))
        self.theme.setAccessibleName("Theme")
        row.addWidget(self.theme)
        lay.addSpacing(6)
        lay.addLayout(row)
        from app import i18n
        row = QHBoxLayout()
        row.addWidget(label("Language"), 1)
        self.language = Segmented([("en", "English"), ("ru", "Русский"), ("ko", "한국어")], i18n.saved_language(db),
                                  skip_translation=True)
        row.addWidget(self.language)
        lay.addSpacing(6)
        lay.addLayout(row)
        self.lang_note = label("", "faint", wrap=True)
        self.lang_note.hide()
        lay.addWidget(self.lang_note)
        from .widgets import button
        self.restart_btn = button("Restart Gaday", "ghost", tip="Close Gaday and open it again in the chosen language")
        self.restart_btn.hide()                           # shown while a new language waits for a restart
        lay.addWidget(self.restart_btn, 0, Qt.AlignmentFlag.AlignLeft)


class AppearancePopover(QFrame):
    """The panel in a floating glass card under the top bar's ◐ button; a click outside closes it."""

    def __init__(self, panel: AppearancePanel, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setObjectName("appearancePopover")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        from .glass import GlassSurface
        self.card = GlassSurface(radius=theme.RADIUS["lg"], raised=True, layer="popover")
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(panel)
        panel.setParent(self.card)
        panel.show()
        outer.addWidget(self.card)
        self.panel = panel
        self.setFixedWidth(420)
        # 0.70.6: the popup takes the keyboard, so its own key (Ctrl+Shift+A or the person's own) and Esc close it
        self.close_key = QShortcut(QKeySequence("Ctrl+Shift+A"), self, self.hide)
        self.close_key.setContext(Qt.ShortcutContext.WindowShortcut)

    def set_close_keys(self, keys: str) -> None:
        self.close_key.setKey(QKeySequence(keys or ""))
        self.close_key.setEnabled(bool(keys))

    def open_at(self, anchor: QWidget) -> None:
        self.adjustSize()
        g = anchor.mapToGlobal(QPoint(anchor.width(), anchor.height() + 6))
        x = g.x() - self.width()
        scr = anchor.screen().availableGeometry() if anchor.screen() else None
        if scr is not None:
            x = max(scr.left() + 6, min(x, scr.right() - self.width() - 6))
            self.setMaximumHeight(scr.height() - 20)
        self.move(x, g.y())
        self.show()
        self.raise_()
