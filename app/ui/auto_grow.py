"""The message box: one line when empty, grows smoothly with what you type, scrolls past a maximum (0.26.1).

Like the composers of Claude or ChatGPT:
  * it starts one line high (never lower than ``min_height``)
  * it grows with the text, counting lines that wrap at the right edge as well as Shift+Enter line breaks
  * past ``max_lines`` (or ``max_fraction`` of the window's height, whichever is smaller) it stops growing and
    scrolls inside instead
  * when text is deleted it shrinks back to fit; when it is cleared (after sending) it snaps straight back to one line
  * height changes are animated (about 120 ms) unless animations are off in Settings or in Windows

Wrapping is measured with a QTextDocument laid out at the box's own width and font, so it matches what is shown.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QTextDocument, QTextOption
from PySide6.QtWidgets import QPlainTextEdit

from . import glass


class AutoGrowTextEdit(QPlainTextEdit):
    image_pasted = Signal(object)      # 0.58.1: Ctrl+V of a screenshot or a copied picture (a QImage)
    files_pasted = Signal(list)        # 0.58.1: Ctrl+V of files copied in File Explorer (paths)
    ANIM_MS = 120
    MEASURE_LIMIT = 40_000          # a huge paste: no need to lay out every line, it is past the maximum anyway

    def __init__(self, parent=None, *, min_height: int = 40, max_lines: int = 10, max_fraction: float = 0.4):
        super().__init__(parent)
        self.min_height = min_height
        self.max_lines = max_lines
        self.max_fraction = max_fraction
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)   # long words and links wrap too
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.ANIM_MS)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._apply_height)
        self._target = min_height
        self._last_width = -1
        self.setFixedHeight(min_height)
        self.textChanged.connect(self.refit)

    # ---------------------------------------------------------------- pasting pictures and files (0.58.1)
    @staticmethod
    def _local_files(mime) -> list[str]:
        if not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile() and u.toLocalFile()]

    def canInsertFromMimeData(self, source) -> bool:
        return source.hasImage() or bool(self._local_files(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        files = self._local_files(source)
        if files:                                          # files copied in File Explorer: attach them, not their paths
            self.files_pasted.emit(files)
            return
        if source.hasImage() and not source.text().strip():
            img = source.imageData()
            if img is not None and not getattr(img, "isNull", lambda: True)():
                self.image_pasted.emit(img)                 # a screenshot (Win+Shift+S, Print Screen) or a copied picture
                return
        super().insertFromMimeData(source)

    # ---------------------------------------------------------------- measuring

    def _chrome(self) -> int:
        """Height around the text area: frame and padding."""
        vp = self.viewport().height()
        if self.isVisible() and vp > 0:
            return max(0, self.height() - vp)
        m = self.contentsMargins()
        return m.top() + m.bottom() + 2 * self.frameWidth()

    def _line_height(self) -> float:
        return self.fontMetrics().lineSpacing()

    def content_height(self) -> float:
        """Height the text needs at the current width, wrapped lines included."""
        text = self.toPlainText()
        margin = self.document().documentMargin()
        if not text:
            return self._line_height() + 2 * margin
        doc = QTextDocument()
        doc.setDefaultFont(self.font())
        doc.setDocumentMargin(margin)
        opt = QTextOption(self.document().defaultTextOption())
        opt.setWrapMode(self.wordWrapMode())
        doc.setDefaultTextOption(opt)
        doc.setPlainText(text[: self.MEASURE_LIMIT])
        width = self.viewport().width() if self.viewport().width() > 0 else max(50, self.width() - self._chrome())
        doc.setTextWidth(max(20, width))
        return doc.size().height()

    def min_box_height(self) -> int:
        return max(self.min_height, int(self._line_height() + 2 * self.document().documentMargin() + self._chrome()))

    def max_box_height(self) -> int:
        by_lines = int(self.max_lines * self._line_height() + 2 * self.document().documentMargin() + self._chrome())
        win = self.window()
        if win is not None and win is not self and win.height() > 0:
            by_lines = min(by_lines, int(win.height() * self.max_fraction))
        return max(self.min_box_height(), by_lines)

    def wanted_height(self) -> int:
        lo, hi = self.min_box_height(), self.max_box_height()
        return max(lo, min(hi, int(round(self.content_height() + self._chrome()))))

    @property
    def at_max(self) -> bool:
        return self._target >= self.max_box_height() and self.content_height() + self._chrome() > self._target

    # ---------------------------------------------------------------- resizing

    def refit(self) -> None:
        target = self.wanted_height()
        overflow = self.content_height() + self._chrome() > target + 1
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if overflow else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if target == self._target and not self._anim.state() == QVariantAnimation.State.Running:
            if self.height() != target:
                self.setFixedHeight(target)
            return
        self._target = target
        self._anim.stop()
        snap = (not self.toPlainText()) or not self.isVisible() or not glass.STATE.animations
        if snap:                                        # cleared after sending: straight back to one line
            self._apply_height(target)
            return
        self._anim.setStartValue(self.height())
        self._anim.setEndValue(target)
        self._anim.start()

    def _apply_height(self, h) -> None:
        h = int(h)
        if h != self.height():
            self.setFixedHeight(h)
        if not self.at_max:                             # everything fits: keep the first line in view while growing
            self.verticalScrollBar().setValue(0)
        else:
            self.ensureCursorVisible()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != self._last_width:        # a new width changes where lines wrap
            self._last_width = e.size().width()
            QTimer.singleShot(0, self.refit)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.refit)


def boxed(edit, layer: str = "composer"):
    """0.60: put a growing box inside the same glass frame as Chat's message box, so it reads as a box to type in (on its
    own, the composer style is see-through and borderless and only works inside such a frame)."""
    from PySide6.QtWidgets import QSizePolicy, QVBoxLayout
    box = glass.GlassSurface(layer=layer, cast_shadow=False)           # lines up with the fields above and below
    box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)   # as tall as the text, not the free space
    m = box.contentsMargins()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(m.left() + 10, m.top() + 6, m.right() + 10, m.bottom() + 6)
    lay.addWidget(edit)
    box.edit = edit
    edit.setProperty("kind", "composer")
    return box
