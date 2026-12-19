"""0.59: windows without a title bar, like the agent's window (0.42): a glass panel with its title, an X to close, moved by
dragging its top and resized from the corner. Used by Account…, Add user, Access…, New profile and the director's and
activity windows in Agency; 0.60: by every Gaday window and question (``ask``, ``confirm``, ``inform``), with rounder
corners (theme.RADIUS["xxl"])."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QSizeGrip, QVBoxLayout, QWidget

from .glass import GlassSurface
from .widgets import button, label

DRAG_H = 64
EDGE = 6                    # 0.70.11: a press this close to the border resizes the dialog
# 0.60: corners that run parallel: the window's radius (theme.RADIUS["xxl"]) = the controls' radius (RADIUS["md"]) + INSET,
# so a field or button in a corner has the same curve as the window around it.
INSET = 18


def fit_on_screen(w) -> None:
    """0.70.3: a window taller or wider than the screen's free area (a laptop at 150 %) is made to fit and moved inside it,
    so its buttons can be reached."""
    scr = w.screen() if hasattr(w, "screen") else None
    if scr is None:
        return
    a = scr.availableGeometry()
    width, height = min(w.width(), a.width()), min(w.height(), a.height())
    if (width, height) != (w.width(), w.height()):
        w.resize(max(width, min(w.minimumWidth(), a.width())), max(height, min(w.minimumHeight(), a.height())))
    g = w.frameGeometry()
    x = min(max(g.x(), a.x()), a.right() - g.width() + 1)
    y = min(max(g.y(), a.y()), a.bottom() - g.height() + 1)
    if (x, y) != (g.x(), g.y()):
        w.move(max(a.x(), x), max(a.y(), y))


class FramelessDialog(QDialog):
    """Put the content into ``self.body`` (a QVBoxLayout); ``self.title`` is the heading in the top row."""

    def __init__(self, title: str = "", parent=None, *, resizable: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title or "Gaday")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setProperty("frameless", True)                    # 0.60: no rectangle behind the rounded panel
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.surface = GlassSurface(layer="dialog", cast_shadow=False)
        outer.addWidget(self.surface)
        lay = QVBoxLayout(self.surface)
        lay.setContentsMargins(INSET, INSET, INSET, INSET)        # 0.60: concentric with the controls (see INSET)
        lay.setSpacing(8)
        head = QHBoxLayout()
        self.title = label(title, "h2", wrap=True)
        head.addWidget(self.title, 1)
        self.head = head
        from .icons import IconButton
        self.close_btn = IconButton("close", "Close this window (Esc)", "Close", parent=self.surface, size=32, icon_size=16)
        self.close_btn.clicked.connect(self.reject)
        head.addSpacing(6)
        head.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(head)
        inner = QWidget(self.surface)
        self.body = QVBoxLayout(inner)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        lay.addWidget(inner, 1)
        self.grip = None
        if resizable:                              # an invisible hot corner: no extra row under the buttons
            self.grip = QSizeGrip(self.surface)
            self.grip.setFixedSize(22, 22)
            self.grip.setStyleSheet("QSizeGrip { image: none; background: transparent; }")
            self.grip.setToolTip("Drag to resize")
        self._drag_from: QPoint | None = None
        self.setMouseTracking(True)
        self.surface.setMouseTracking(True)

    def showEvent(self, e):
        super().showEvent(e)
        fit_on_screen(self)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.grip is not None:
            self.grip.move(self.surface.width() - self.grip.width() - 4, self.surface.height() - self.grip.height() - 4)
            self.grip.raise_()

    def set_title(self, text: str) -> None:
        self.title.setText(text)
        self.setWindowTitle(text)

    # moving without a frame ---------------------------------------------------------------------------------------
    def _edges(self, pos) -> Qt.Edge:
        """0.70.11 (19): which edges a press near the border grabs (every dialog resizes from any edge)."""
        m, e = EDGE, Qt.Edge(0)
        if self.grip is None:
            return e
        if pos.x() <= m:
            e |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - m:
            e |= Qt.Edge.RightEdge
        if pos.y() <= m:
            e |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - m:
            e |= Qt.Edge.BottomEdge
        return e

    def mousePressEvent(self, e):
        edges = self._edges(e.position().toPoint()) if e.button() == Qt.MouseButton.LeftButton else Qt.Edge(0)
        if edges != Qt.Edge(0):
            wh = self.windowHandle()
            if wh is not None and wh.startSystemResize(edges):
                e.accept()
                return
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() <= DRAG_H:
            wh = self.windowHandle()
            if wh is not None and wh.startSystemMove():          # Windows moves it (snapping, smooth)
                e.accept()
                return
            self._drag_from = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if not e.buttons():
            ed = self._edges(e.position().toPoint())
            cur = {Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor, Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
                   Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor, Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
                   Qt.Edge.LeftEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
                   Qt.Edge.RightEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
                   Qt.Edge.RightEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
                   Qt.Edge.LeftEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor}.get(ed)
            if cur is not None:
                self.setCursor(cur)
            else:
                self.unsetCursor()
        if self._drag_from is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_from)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag_from = None
        super().mouseReleaseEvent(e)


# -- 0.60: questions and notices in the same windows (instead of Windows' own message boxes) ---------------------------
def ask(parent, title: str, text: str, buttons, *, default: str | None = None, detail: str | None = None,
        exact: bool = False, width: int = 500) -> str | None:
    """Show ``text`` with ``buttons`` (a list of (key, text, kind)) and return the key pressed, or None when closed (×, Esc).
    ``detail``: a longer text in a box below. ``exact``: the text is shown exactly as given (not translated)."""
    dlg = FramelessDialog(title, parent, resizable=bool(detail))
    dlg.setMinimumWidth(width)
    msg = label("", wrap=True)
    if exact:
        msg.setProperty("i18n_skip", True)
    msg.setText(text)
    msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    dlg.body.addWidget(msg)
    dlg.message = msg
    if detail:
        box = QPlainTextEdit()
        box.setReadOnly(True)
        box.setProperty("i18n_skip", True)
        box.setPlainText(detail)
        box.setMinimumHeight(180)
        dlg.body.addWidget(box, 1)
        dlg.detail = box
    row = QHBoxLayout()
    row.addStretch(1)
    dlg.choice = None
    dlg.buttons = {}
    for key, txt, kind in buttons:
        b = button(txt, kind)
        b.setAutoDefault(key == default)
        b.setDefault(key == default)
        b.clicked.connect(lambda _c=False, k=key: (setattr(dlg, "choice", k), dlg.accept()))
        row.addWidget(b)
        dlg.buttons[key] = b
    dlg.body.addLayout(row)
    dlg.adjustSize()
    dlg.exec()
    return dlg.choice


def confirm(parent, title: str, text: str, yes: str = "Yes", no: str = "No", *, default_yes: bool = False) -> bool:
    return ask(parent, title, text, [("no", no, "ghost"), ("yes", yes, "primary")],
               default="yes" if default_yes else "no") == "yes"


def inform(parent, title: str, text: str, detail: str | None = None) -> None:
    ask(parent, title, text, [("ok", "OK", "primary")], default="ok", detail=detail)


def get_text(parent, title: str, caption: str, text: str = "", *, multiline: bool = False,
             items: list[str] | None = None, editable: bool = True) -> tuple[str, bool]:
    """Like QInputDialog.getText / getMultiLineText / getItem, in Gaday's window: (text, True) or ("", False)."""
    from PySide6.QtWidgets import QComboBox, QLineEdit
    dlg = FramelessDialog(title, parent, resizable=multiline)
    dlg.setMinimumWidth(560 if multiline else 460)
    dlg.body.addWidget(label(caption, "muted", wrap=True))
    if items is not None:
        field = QComboBox()
        field.setEditable(editable)
        field.addItems(items)
        if text:
            field.setCurrentText(text)
        value = field.currentText
    elif multiline:
        from .auto_grow import AutoGrowTextEdit, boxed
        field = AutoGrowTextEdit(min_height=120, max_lines=18, max_fraction=0.6)
        field.setPlainText(text)
        value = field.toPlainText
    else:
        field = QLineEdit(text)
        field.selectAll()
        value = field.text
    dlg.body.addWidget(boxed(field) if multiline and items is None else field, 1 if multiline else 0)
    row = QHBoxLayout()
    row.addStretch(1)
    cancel, ok = button("Cancel", "ghost"), button("OK", "primary")
    cancel.clicked.connect(dlg.reject)
    ok.clicked.connect(dlg.accept)
    ok.setDefault(not multiline)
    row.addWidget(cancel)
    row.addWidget(ok)
    dlg.body.addLayout(row)
    dlg.field = field
    field.setFocus()
    if dlg.exec() == QDialog.DialogCode.Accepted:
        return value(), True
    return "", False
