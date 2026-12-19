"""The parts of a conversation shared by Gaday AI's chat and Gaday DevGuide (0.80.13: moved out of chat_view.py so
DevGuide can show answers and your messages exactly as Gaday does without Gaday AI's chat page and backend):
``MarkdownView`` (an answer: Markdown, code blocks, links in Gaday's green, sized to its text) and ``UserBubble`` (your
message, folded when long)."""
from __future__ import annotations

import math

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPainterPath, QPalette
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser, QVBoxLayout

from app.ui.markdown_safe import safe_markdown
from app.ui.mathtext import readable_math

from . import glass, theme
from .codeblocks import style_code_blocks
from .widgets import button, label
from ..i18n import skip as i18n_skip


class MarkdownView(QTextBrowser):
    """Read-only markdown that sizes itself to its content (no inner scrollbars).

    0.32: it never scrolls its own content. Before, when its height came out a little short of the text (Windows display
    scaling, a font that changed, a monitor with a different DPI), the mouse wheel over an answer scrolled the text
    *inside* the answer: the first lines slid out of view and an empty band opened between the answer and its buttons.
    Now the wheel always goes to the conversation, the inner scroll position is held at 0, and any leftover scroll
    range makes the view taller instead.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenExternalLinks(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDefaultStyleSheet(theme.MARKDOWN_CSS)
        self._link_colour()
        self.setFont(theme.chat_font())                     # 0.78: Appearance → Text in conversations
        self.document().setDefaultFont(theme.chat_font())
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        vbar = self.verticalScrollBar()
        vbar.valueChanged.connect(self._hold_top)
        vbar.rangeChanged.connect(self._range_changed)
        self.horizontalScrollBar().valueChanged.connect(lambda v: v and self.horizontalScrollBar().setValue(0))
        self._refit_pending = False

    def set_markdown(self, text: str, highlight: bool = True) -> None:
        self._md = (text, highlight)
        # 0.38.1: a stray tag no longer hides the rest of the answer; 0.70.4: LaTeX formulas shown as readable text
        self.setMarkdown(safe_markdown(readable_math(text)))
        style_code_blocks(self.document(), highlight)
        self._fit()

    def _link_colour(self) -> None:
        """Links in Gaday's green (0.61; Qt drew Markdown links in its default blue, hard to read on dark glass)."""
        pal = self.palette()
        pal.setColor(QPalette.ColorRole.Link, theme.c("mint"))
        pal.setColor(QPalette.ColorRole.LinkVisited, theme.c("mint"))
        self.setPalette(pal)

    def theme_changed(self) -> None:
        """0.61: Dark or Light was chosen: the text is drawn again in the new colours."""
        self.document().setDefaultStyleSheet(theme.MARKDOWN_CSS)
        self._link_colour()
        self.setFont(theme.chat_font())
        self.document().setDefaultFont(theme.chat_font())
        md = getattr(self, "_md", None)
        if md is not None:
            self.set_markdown(*md)

    def _chrome(self) -> int:
        """Height around the text: frame and margins (the viewport is this much shorter than the widget)."""
        m = self.contentsMargins()
        vm = self.viewportMargins()
        return m.top() + m.bottom() + vm.top() + vm.bottom()

    def _fit(self, *_):
        self.document().setTextWidth(max(120, self.viewport().width()))
        need = math.ceil(self.document().size().height()) + self._chrome() + 6
        if need != self.height() or self.maximumHeight() != need:
            self.setFixedHeight(need)
        self._hold_top()

    def _hold_top(self, *_):
        vbar = self.verticalScrollBar()
        if vbar.value() != 0:
            vbar.setValue(0)

    def _range_changed(self, _lo: int, hi: int) -> None:
        """The text no longer fits (the layout changed without a resize): measure again once the event loop is idle,
        and if it still does not fit, grow by what is missing."""
        if hi > 0 and not self._refit_pending:
            self._refit_pending = True
            QTimer.singleShot(0, self, self._refit)

    def _refit(self) -> None:
        self._refit_pending = False
        self._fit()
        extra = self.verticalScrollBar().maximum()
        if extra > 0:
            self.setFixedHeight(self.height() + extra)
        self._hold_top()

    def wheelEvent(self, e):
        e.ignore()                       # always scroll the conversation, never the inside of an answer (no Ctrl+wheel zoom)

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._hold_top()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self, self._refit)        # measured while hidden (no real width): measure again on screen

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            QTimer.singleShot(0, self, self._refit)

    def event(self, e):
        r = super().event(e)
        if e.type() in _SCREEN_EVENTS:                  # moved to a monitor with another scale: fonts measure differently
            QTimer.singleShot(0, self, self._refit)
        return r


_SCREEN_EVENTS = tuple(t for t in (getattr(QEvent.Type, "ScreenChangeInternal", None),
                                   getattr(QEvent.Type, "DevicePixelRatioChange", None)) if t is not None)


def collapse_text(text: str, lines: int = 8, chars: int = 600) -> str | None:
    """0.40: the start of a long message (to show folded), or None when it is short enough to show whole."""
    rows = text.splitlines()
    if len(rows) <= lines + 2 and len(text) <= chars + 150:
        return None
    head = "\n".join(rows[:lines])
    if len(head) > chars:
        cut = head.rfind(" ", 0, chars)
        head = head[: cut if cut > chars // 2 else chars]
    return head.rstrip() + " …"


class UserBubble(QFrame):
    MAX_TEXT_W = 560
    toggled = Signal(bool)                 # 0.40: a long message was opened (True) or folded again

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 10, 16, 10)
        self.full = text
        self.short = collapse_text(text)
        self.expanded = self.short is None
        self.text = label(self.short or text, wrap=True)
        i18n_skip(self.text)                 # 0.51: your own words are never translated
        self.text.setFont(theme.chat_font())                # 0.78: Appearance → Text in conversations
        self.text.setMaximumWidth(self.MAX_TEXT_W)
        fm = QFontMetrics(self.text.font())
        w = fm.boundingRect(0, 0, self.MAX_TEXT_W, 100000, int(Qt.TextFlag.TextWordWrap), text).width()
        self.text.setMinimumWidth(min(self.MAX_TEXT_W, w + 6))     # size the bubble to its text, not to the layout
        lay.addWidget(self.text)
        self.more = None
        if self.short is not None:                               # a long message is shown folded; click to open it
            self.more = button("Show more", "ghost", tip="Show the whole message")
            self.more.clicked.connect(self.toggle)
            lay.addWidget(self.more, 0, Qt.AlignmentFlag.AlignRight)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip("Click to show the whole message")

    def theme_changed(self) -> None:
        """0.78: Appearance → Text in conversations: the new font and size, and the bubble sized to it again."""
        self.text.setFont(theme.chat_font())
        fm = QFontMetrics(self.text.font())
        shown = self.full if self.expanded else (self.short or self.full)
        w = fm.boundingRect(0, 0, self.MAX_TEXT_W, 100000, int(Qt.TextFlag.TextWordWrap), shown).width()
        self.text.setMinimumWidth(min(self.MAX_TEXT_W, w + 6))
        self.updateGeometry()

    def toggle(self) -> None:
        if self.short is None:
            return
        self.expanded = not self.expanded
        self.text.setText(self.full if self.expanded else self.short)
        self.more.setText("Show less" if self.expanded else "Show more")
        self.setToolTip("" if self.expanded else "Click to show the whole message")
        self.setCursor(Qt.CursorShape.ArrowCursor if self.expanded else Qt.CursorShape.PointingHandCursor)
        self.toggled.emit(self.expanded)

    def mouseReleaseEvent(self, e):
        # a click on a folded message opens it (selecting text in an open one is left alone)
        if self.short is not None and not self.expanded and e.button() == Qt.MouseButton.LeftButton:
            self.toggle()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
        p.fillPath(path, theme.c("user_bubble") if glass.STATE.glass else theme.c("user_bubble_solid"))
