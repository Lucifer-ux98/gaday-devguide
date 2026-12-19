"""Pages that fit the window at any size (0.32).

Before, a page could not get narrower than its widest line: a long check-box text, a combo box sized to its longest
item, a label that never wrapped. Making the window smaller then pushed the cards past its right edge (a sideways
scroll bar, the right side cut off). Now every page's cards always fill the page from its left margin to its right
margin and follow the window as it is resized:

* ``WrapCheckBox`` — a check box whose text wraps onto more lines when there is not room;
* combo boxes may become narrower than their longest item (the shown text is shortened);
* long plain labels wrap;
* scroll areas that hold a page's content never scroll sideways.

The rules apply to every widget inside a widget marked ``responsive`` (all pages but the chat), including widgets a
page adds later (lists that refill, rows that appear), because they are applied when Qt first polishes a widget, just
before it is shown. A widget can opt out with the ``keep_width`` property.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLayout, QScrollArea, QSizePolicy,
                               QSpacerItem, QStyle, QStyleOptionButton, QStylePainter, QWidget, QWidgetItem)

COMBO_MIN_W = 120        # a combo box can shrink to this, its text shortened with "…"
LABEL_WRAP_W = 240       # a plain label wider than this on one line wraps instead of widening the page
TEXT_MIN_W = 120         # the narrowest a wrapped check-box text gets


class WrapCheckBox(QCheckBox):
    """A check box whose text wraps when the row is too narrow for it on one line. The box sits beside the first line."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        sp = self.sizePolicy()
        sp.setHeightForWidth(True)
        sp.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        self.setSizePolicy(sp)

    def _opt(self) -> QStyleOptionButton:
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        return opt

    def _text_x(self) -> int:
        """Where the text starts: after the box and the spacing."""
        opt = self._opt()
        r = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, opt, self)
        if r.left() > 0:
            return r.left()
        ind = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        return ind.right() + 1 + self.style().pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, opt, self)

    def _one_line(self) -> QSize:
        return super().sizeHint()

    def _text_flags(self) -> int:
        return int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

    def _text_height(self, width: int) -> int:
        tw = max(20, width - self._text_x())
        return self.fontMetrics().boundingRect(QRect(0, 0, tw, 100_000), self._text_flags(), self.text()).height()

    def _wraps(self, width: int | None = None) -> bool:
        return (width if width is not None else self.width()) < self._one_line().width()

    def minimumSizeHint(self) -> QSize:
        one = self._one_line()
        w = min(one.width(), self._text_x() + TEXT_MIN_W)
        return QSize(w, self.heightForWidth(w))

    def sizeHint(self) -> QSize:
        return self._one_line()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        one = self._one_line().height()
        if not self._wraps(width):
            return one
        return max(one, self._text_height(width) + (one - self.fontMetrics().height()))

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, e):
        if not self._wraps():
            super().paintEvent(e)
            return
        p = QStylePainter(self)
        opt = self._opt()
        one = self._one_line().height()
        opt.text = ""
        opt.rect = QRect(0, 0, self.width(), one)               # the box beside the first line
        p.drawControl(QStyle.ControlElement.CE_CheckBox, opt)
        group = QPalette.ColorGroup.Disabled if not self.isEnabled() else QPalette.ColorGroup.Normal
        p.setPen(self.palette().color(group, QPalette.ColorRole.WindowText))
        x = self._text_x()
        top = (one - self.fontMetrics().height()) // 2
        p.drawText(QRect(x, top, self.width() - x, self.height() - top), self._text_flags(), self.text())


def kept(w: QWidget) -> bool:
    p = w
    while p is not None:
        if p.property("keep_width"):
            return True
        if p.property("responsive"):
            return False
        p = p.parentWidget()
    return False


def shrink(w: QWidget) -> None:
    """Let one widget get narrower than its natural width (see the module text)."""
    if kept(w):
        return
    if isinstance(w, QComboBox):
        if w.minimumWidth() == 0 and w.minimumSizeHint().width() > COMBO_MIN_W:
            w.setMinimumWidth(COMBO_MIN_W)           # its preferred (natural) width stays: it only shrinks when it must
    elif isinstance(w, QLabel) and not isinstance(w.parent(), QComboBox):
        if (not w.wordWrap() and w.pixmap().isNull() and w.text() and "\n" not in w.text()
                and w.minimumWidth() == 0 and w.sizeHint().width() > LABEL_WRAP_W
                and w.textFormat() != Qt.TextFormat.RichText and not w.text().lstrip().startswith("<")):
            w.setWordWrap(True)
    elif isinstance(w, QScrollArea) and w.widgetResizable():
        w.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


def in_responsive(w: QWidget) -> bool:
    p = w
    while p is not None:
        if p.property("responsive"):
            return True
        p = p.parentWidget()
    return False


def apply_tree(root: QWidget) -> None:
    for w in [root, *root.findChildren(QWidget)]:
        shrink(w)


def mark(page: QWidget) -> None:
    """Make a page (and everything it ever shows) fit the window. Installs the application-wide rule once."""
    page.setProperty("responsive", True)
    install()
    apply_tree(page)


class _Polisher(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Polish and isinstance(obj, QWidget) and in_responsive(obj):
            shrink(obj)
        return False


_filter: _Polisher | None = None


def install() -> None:
    global _filter
    app = QApplication.instance()
    if app is None or (_filter is not None and _filter.parent() is app):
        return
    _filter = _Polisher(app)
    app.installEventFilter(_filter)


class FlowLayout(QLayout):
    """A row that wraps: its items sit side by side while they fit and continue on the next line when they do not.

    It takes the same calls as the QHBoxLayout rows it replaces — ``addWidget(w, stretch)``, ``addLayout``,
    ``addStretch`` — so a row keeps its look at full width. On each line, the room left over goes to the items with a
    stretch (a stretch on its own just pushes what follows to the right end of the line). An item wider than the line
    gets the whole line, at least its minimum width. Keep a label with its field by putting both in ``pair()``.
    """

    def __init__(self, parent=None, spacing: int = 8, line_spacing: int = 6):
        super().__init__(parent)
        self._items: list[tuple] = []          # (QLayoutItem, stretch)
        self._h, self._v = spacing, line_spacing
        self._hfw: tuple[int, int] | None = None   # 0.48: (width, height) until the layout changes, as Qt's own layouts do
        self.setContentsMargins(0, 0, 0, 0)

    def invalidate(self):
        """Qt calls this whenever an item, a child's size or text, or the margins change, and for every nested layout
        before a relayout, so the cached height is never used after a change."""
        self._hfw = None
        super().invalidate()

    # -- the QHBoxLayout-style API ---------------------------------------------------------------------------------
    def addItem(self, item):
        self._items.append((item, 0))
        self.invalidate()

    def addWidget(self, w, stretch: int = 0, alignment=None):
        self.addChildWidget(w)
        self._items.append((QWidgetItem(w), stretch))
        self.invalidate()

    def addLayout(self, lay, stretch: int = 0):
        self.addChildLayout(lay)
        self._items.append((lay, stretch))
        self.invalidate()

    def addStretch(self, stretch: int = 1):
        self._items.append((QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum), max(1, stretch)))
        self.invalidate()

    def addSpacing(self, size: int):
        self._items.append((QSpacerItem(size, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum), 0))
        self.invalidate()

    def setSpacing(self, spacing: int):
        self._h = spacing
        self.invalidate()

    def spacing(self) -> int:
        return self._h

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i][0] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            item = self._items.pop(i)[0]
            self.invalidate()
            return item
        return None

    def indexOf(self, w) -> int:
        return next((i for i, (it, _s) in enumerate(self._items) if it.widget() is w), -1)

    # -- sizes --------------------------------------------------------------------------------------------------------
    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        c = self._hfw
        if c is not None and c[0] == width:
            return c[1]
        h = self._arrange(QRect(0, 0, width, 0), apply=False)
        self._hfw = (width, h)
        return h

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def _visible(self):
        return [(it, s) for it, s in self._items if not it.isEmpty() or isinstance(it, QSpacerItem)]

    def _margins(self):
        m = self.contentsMargins()
        return m.left() + m.right(), m.top() + m.bottom()

    def sizeHint(self) -> QSize:
        items = [it for it, _s in self._visible() if not isinstance(it, QSpacerItem) or it.sizeHint().width()]
        w = sum(it.sizeHint().width() for it in items) + self._h * max(0, len(items) - 1)
        h = max((it.sizeHint().height() for it in items), default=0)
        mw, mh = self._margins()
        return QSize(w + mw, h + mh)

    def minimumSize(self) -> QSize:
        items = [it for it, _s in self._visible() if not isinstance(it, QSpacerItem)]
        w = max((it.minimumSize().width() for it in items), default=0)
        h = max((it.minimumSize().height() for it in items), default=0)
        mw, mh = self._margins()
        return QSize(w + mw, h + mh)

    @staticmethod
    def _item_h(it, w: int) -> int:
        if it.hasHeightForWidth():
            return max(it.minimumSize().height(), it.heightForWidth(w))
        return it.sizeHint().height()

    def _arrange(self, rect, apply: bool) -> int:
        m = self.contentsMargins()
        x0, y = rect.x() + m.left(), rect.y() + m.top()
        avail = max(1, rect.width() - m.left() - m.right())
        lines, line, used = [], [], 0
        for it, stretch in self._visible():
            spacer = isinstance(it, QSpacerItem)
            w = 0 if spacer else min(avail, max(it.minimumSize().width(), it.sizeHint().width()))
            gap = self._h if line and not spacer else 0
            if line and not spacer and used + gap + w > avail:
                lines.append(line)
                line, used, gap = [], 0, 0
            line.append([it, stretch, w])
            used += gap + w
        if line:
            lines.append(line)
        for line in lines:
            real = [e for e in line if not isinstance(e[0], QSpacerItem)]
            used = sum(e[2] for e in real) + self._h * max(0, len(real) - 1)
            left = max(0, avail - used)
            stretchers = [e for e in line if e[1] > 0]
            total = sum(e[1] for e in stretchers)
            if left and total:
                for e in stretchers:
                    e[2] += left * e[1] // total
            if not real:
                continue
            hs = [self._item_h(e[0], e[2]) for e in real]
            lh = max(hs)
            x = x0
            for e in line:
                it, _s, w = e
                if isinstance(it, QSpacerItem):
                    x += w
                    continue
                h = self._item_h(it, w)
                if apply:
                    it.setGeometry(QRect(x, y + (lh - h) // 2, w, h))
                x += w + self._h
            y += lh + self._v
        return max(0, y - self._v - rect.y() + m.bottom()) if lines else m.top() + m.bottom()


class ColumnGrid(QWidget):
    """0.80.13: items in equal columns, as many as fit (``min_col`` pixels each, up to ``max_cols``), filled row by row
    and re-placed when the width changes (the window resized, the sidebar shown or hidden)."""

    def __init__(self, min_col: int = 320, max_cols: int = 4, h_spacing: int = 24, v_spacing: int = 8, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QGridLayout
        self.min_col, self.max_cols = min_col, max_cols
        self.items: list[QWidget] = []
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(h_spacing)
        self.grid.setVerticalSpacing(v_spacing)
        self.cols = 0

    def add(self, w: QWidget) -> None:
        self.items.append(w)
        self._place(max(1, self.cols))

    def columns_for(self, width: int) -> int:
        return max(1, min(self.max_cols, (width + self.grid.horizontalSpacing()) // (self.min_col + self.grid.horizontalSpacing())))

    def _place(self, cols: int) -> None:
        for w in self.items:
            self.grid.removeWidget(w)
        for i, w in enumerate(self.items):
            self.grid.addWidget(w, i // cols, i % cols)
        for c in range(self.max_cols):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self.cols = cols

    def fit(self) -> None:
        cols = self.columns_for(self.width())
        if cols != self.cols:
            self._place(cols)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def showEvent(self, e):           # a hidden page gets its resize only when shown
        super().showEvent(e)
        self.fit()


def pair(*widgets, spacing: int = 8) -> QWidget:
    """Widgets that stay on one line together inside a FlowLayout (a label and its field)."""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(spacing)
    for w in widgets:
        lay.addWidget(w)
    return box
