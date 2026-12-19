"""The interface language (0.51): English or Russian; Korean since 0.66 (``ko.json``, built like ``ru.json``).

Gaday's interface text is written in English in the code. When Russian is chosen, Gaday translates text as Qt shows it:
the text of labels, buttons, tooltips, placeholders, window titles, menus, list and combo items and message boxes goes
through ``tr()`` on its way into the widget (``install()`` wraps those Qt methods, and widgets made with text in their
constructor are translated when Qt first polishes them).

``tr()`` looks a text up in three ways, in order:
  1. exactly (``ru.json`` → ``exact``),
  2. as a pattern for text built from parts (``"F:Running on the {}."``; the values in ``{}`` are translated too if
     they are known texts themselves),
  3. by replacing every known phrase inside a longer text (for text glued together from several pieces).
Text that is not interface text (your messages, model answers, file names, document text) is never touched: answers
are shown as Markdown, which is not translated, and widgets that show your content are marked with ``skip()``.

What models write is not translated either; with Russian chosen, models are asked to answer in Russian unless you write
in another language. The choice is stored in the setting ``ui_language`` and applies after a restart."""
from __future__ import annotations

import json
import re
from pathlib import Path

LANGS = {"en": "English", "ru": "Русский", "ko": "한국어"}       # 0.66: Korean
SETTING = "ui_language"
HERE = Path(__file__).resolve().parent

_lang = "en"
_missing: set | None = None                                    # texts that had no translation (collected by tests)
_LATIN = re.compile(r"[A-Za-z]{2}")


class _Table:
    """One language's translations: exact texts, patterns for texts built from parts, phrases inside longer texts."""

    def __init__(self, data: dict):
        self.exact: dict[str, str] = {}
        self.tmpl: list[tuple[re.Pattern, str, bool]] = []     # (pattern, translation, short: few fixed words)
        self.fmt: dict[str, str] = {}                           # "Saved to {}" -> its translation, for fmt()
        for k, v in (data.get("exact") or {}).items():
            if not v:
                continue
            if k.startswith("F:"):
                self.fmt[k[2:]] = v
                fixed = k[2:].replace("{}", "").strip()
                if k.count("{}") and fixed:
                    self.tmpl.append((_template(k[2:]), v, len(fixed) < 10))
            else:
                self.exact[k] = v
        # the most specific pattern first: the one with the most fixed text ("{}  {}" comes last)
        self.tmpl.sort(key=lambda t: -len(re.sub(r"\(\.\*\?\)|[\\^$]", "", t[0].pattern)))
        self.upper = {k.upper(): v.upper() for k, v in self.exact.items() if len(k) < 60}
        # phrases that can be replaced inside longer text: at least two words, not too short
        self.frag = sorted(((k, v) for k, v in self.exact.items() if len(k) >= 12 and " " in k.strip()),
                           key=lambda kv: -len(kv[0]))
        self.cache: dict[tuple, str] = {}


_EMPTY = _Table({})
_table = _EMPTY
_tables: dict[str, _Table] = {}


def _table_for(lang: str | None, path: Path | None = None) -> _Table:
    if lang not in LANGS or lang == "en":
        return _EMPTY
    t = _tables.get(lang)
    if t is None or path is not None:
        p = path or HERE / f"{lang}.json"
        try:
            t = _Table(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            t = _EMPTY
        _tables[lang] = t
    return t


def language() -> str:
    return _lang


def default_language() -> str:
    """Russian or Korean when Windows (or the system) is set to that language, otherwise English."""
    try:
        from PySide6.QtCore import QLocale
        if QLocale.system().language() == QLocale.Language.Russian:
            return "ru"
        if QLocale.system().language() == QLocale.Language.Korean:
            return "ko"
    except Exception:
        pass
    return "en"


def saved_language(db) -> str:
    try:
        v = db.get_setting(SETTING)
    except Exception:
        v = None
    return v if v in LANGS else default_language()


def save_language(db, lang: str) -> None:
    if lang in LANGS:
        db.set_setting(SETTING, lang)


def _template(key: str) -> re.Pattern:
    parts = key.split("{}")
    return re.compile("^" + "(.*?)".join(re.escape(p) for p in parts) + "$", re.S)


def load(lang: str, path: Path | None = None) -> None:
    """Switch the interface to ``lang`` (``en`` turns translation off)."""
    global _lang, _table
    _lang = lang if lang in LANGS else "en"
    _table = _table_for(_lang, path)
    if _lang != "en" and _table is _EMPTY:                     # the translation file is missing or damaged
        _lang = "en"


def _fill(t: _Table, ru: str, values: list[str]) -> str:
    vals = [t.exact.get(v, t.exact.get(v.strip(), v)) for v in values]
    if re.search(r"\{\d\}", ru):
        return re.sub(r"\{(\d)\}", lambda m: vals[int(m.group(1))] if int(m.group(1)) < len(vals) else m.group(0), ru)
    it = iter(vals)
    return re.sub(r"\{\}", lambda m: next(it, ""), ru)


def tr(text, fragments: bool = True, exact_only: bool = False, lang: str | None = None):
    """``text`` in the chosen language (unchanged in English, for unknown text, and for non-text values).

    ``exact_only`` is for lists that can hold your own names (conversations, files): only known texts are translated.
    ``lang`` asks for another language than the interface's (a phone page in its own language)."""
    t = _table if lang is None else _table_for(lang)
    if t is _EMPTY or not isinstance(text, str) or not text or not _LATIN.search(text):
        return text
    out = t.exact.get(text)
    if out is None and text.isupper():                         # headings shown in capitals ("ACTIVE AGENT")
        out = t.upper.get(text)
    if out is None:
        s = text.strip()
        if s != text and s in t.exact:                         # the same text with spaces around it
            out = text.replace(s, t.exact[s])
    if exact_only or out is not None:
        if out is None and _missing is not None:
            _missing.add(text)
        return text if out is None else out
    key = (text, fragments)
    hit = t.cache.get(key)
    if hit is not None:
        return hit
    single = len(text) <= 80 and "\n" not in text
    for rx, ru, short in t.tmpl:
        if short and not single:                               # "Delete {}" must not rewrite a long text
            continue
        m = rx.match(text)
        if m:
            filled = _fill(t, ru, list(m.groups()))
            if filled != text:                                 # a pattern that changes nothing: try the next one
                out = filled
                break
    if out is None and fragments and "<" not in text and len(text) < 3000:
        out = text
        for en, ru in t.frag:
            if en in out:
                out = out.replace(en, ru)
    if out is None:
        out = text
    if out == text and _missing is not None:
        _missing.add(text)
    if len(t.cache) > 20000:
        t.cache.clear()
    t.cache[key] = out
    return out


def fmt(key: str, *values) -> str:
    """``key`` (a pattern such as ``"Saved to {}"``) filled with ``values``, translated by that pattern directly.
    For text whose values can be long (a path): ``tr`` skips short patterns on long text, ``fmt`` does not."""
    text = key.format(*values)
    t = _table
    ru = t.fmt.get(key) if t is not _EMPTY else None
    return _fill(t, ru, [str(v) for v in values]) if ru else text


def skip(widget) -> None:
    """Never translate this widget (it shows your content, not interface text)."""
    try:
        widget.setProperty("i18n_skip", True)
    except Exception:
        pass


def _skipped(w) -> bool:
    try:
        return bool(w.property("i18n_skip"))
    except Exception:
        return False


_installed = False
_patched: list[tuple[type, str, object]] = []                  # (class, name, what was there before) for uninstall()
_MISSING = object()


def _patch(cls, name: str, new) -> None:
    _patched.append((cls, name, cls.__dict__.get(name, _MISSING)))
    setattr(cls, name, new)


def install(app=None) -> None:
    """Wrap the Qt methods that put interface text into widgets. Does nothing in English."""
    global _installed
    if _installed or _lang == "en":
        return
    _installed = True
    from PySide6 import QtGui, QtWidgets as W
    from PySide6.QtCore import QEvent, QObject

    def wrap1(cls, name, pos=0):
        orig = getattr(cls, name)

        def f(self, *a, **k):
            if len(a) > pos and isinstance(a[pos], str) and not _skipped(self):
                a = list(a)
                a[pos] = tr(a[pos])
            return orig(self, *a, **k)
        f.__name__ = name
        _patch(cls, name, f)

    for cls in (W.QLabel, W.QAbstractButton):
        wrap1(cls, "setText")
    wrap1(W.QWidget, "setToolTip")
    wrap1(W.QWidget, "setWindowTitle")
    for cls in (W.QLineEdit, W.QPlainTextEdit, W.QTextEdit):
        wrap1(cls, "setPlaceholderText")
    wrap1(W.QGroupBox, "setTitle")
    wrap1(W.QMenu, "setTitle")
    wrap1(QtGui.QAction, "setText")
    wrap1(QtGui.QAction, "setToolTip")
    wrap1(W.QMessageBox, "setText")
    wrap1(W.QMessageBox, "setInformativeText")
    wrap1(W.QComboBox, "setItemText", 1)
    wrap1(W.QTabWidget, "setTabText", 1)
    wrap1(W.QTabBar, "setTabText", 1)
    for name in ("setText", "setToolTip"):                     # list rows can hold your own names: known texts only
        orig_it = getattr(W.QListWidgetItem, name)

        def it_set(self, t, _o=orig_it):
            return _o(self, tr(t, exact_only=True) if isinstance(t, str) else t)
        _patch(W.QListWidgetItem, name, it_set)

    def text_arg(a):                                           # addItem(text, …) or addItem(icon, text, …)
        a = list(a)
        for i, v in enumerate(a[:2]):
            if isinstance(v, str):
                a[i] = tr(v)
                break
        return a

    def wrap_add(cls, name):
        orig = getattr(cls, name)

        def f(self, *a, **k):
            if not _skipped(self):
                a = text_arg(a)
            return orig(self, *a, **k)
        _patch(cls, name, f)
    wrap_add(W.QComboBox, "addItem")
    wrap_add(W.QMenu, "addAction")
    wrap_add(W.QMenu, "addMenu")
    wrap_add(W.QTabWidget, "addTab")
    wrap_add(W.QTabBar, "addTab")
    orig_items = W.QComboBox.addItems
    _patch(W.QComboBox, "addItems",
           lambda self, items: orig_items(self, items if _skipped(self) else [tr(x) for x in items]))
    orig_ins = W.QComboBox.insertItem

    def ins(self, i, *a, **k):
        return orig_ins(self, i, *([tr(x) if isinstance(x, str) and not _skipped(self) else x for x in a]), **k)
    _patch(W.QComboBox, "insertItem", ins)
    orig_hdr = W.QTableWidget.setHorizontalHeaderLabels
    _patch(W.QTableWidget, "setHorizontalHeaderLabels", lambda self, labels: orig_hdr(self, [tr(x) for x in labels]))

    # static helpers: message boxes, file and input dialogs
    def args12(a, fragments=True):
        a = list(a)
        for i in (1, 2):
            if len(a) > i and isinstance(a[i], str):
                a[i] = tr(a[i], fragments)
        return a
    for name in ("question", "information", "warning", "critical"):
        orig = getattr(W.QMessageBox, name)
        _patch(W.QMessageBox, name, staticmethod(lambda *a, _o=orig, **k: _o(*args12(a), **k)))
    for name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName", "getExistingDirectory"):
        orig = getattr(W.QFileDialog, name)

        def fd(*a, _o=orig, _n=name, **k):
            a = list(a)
            if len(a) > 1 and isinstance(a[1], str):
                a[1] = tr(a[1])
            if _n != "getExistingDirectory" and len(a) > 3 and isinstance(a[3], str):
                a[3] = tr(a[3], fragments=False)
            for kk in ("caption", "filter"):
                if isinstance(k.get(kk), str):
                    k[kk] = tr(k[kk], fragments=False)
            return _o(*a, **k)
        _patch(W.QFileDialog, name, staticmethod(fd))
    for name in ("getText", "getItem", "getInt", "getMultiLineText"):
        orig = getattr(W.QInputDialog, name)
        _patch(W.QInputDialog, name, staticmethod(lambda *a, _o=orig, **k: _o(*args12(a), **k)))

    # text given to constructors: translated when Qt first polishes the widget
    polish = QEvent.Type.Polish

    class Polisher(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == polish and isinstance(obj, W.QWidget) and not _skipped(obj):
                try:
                    translate_widget(obj)
                except Exception:
                    pass
            return False
    app = app or W.QApplication.instance()
    if app is not None:
        app._gaday_polisher = Polisher(app)
        app.installEventFilter(app._gaday_polisher)
        try:                                                   # Qt's own texts: Yes/No, Cancel, Copy, Select All …
            from PySide6.QtCore import QLibraryInfo, QTranslator
            qt = QTranslator(app)                              # Gaday's own copy first (packaged builds), then PySide6's
            if qt.load(f"qtbase_{_lang}", str(HERE)) or \
                    qt.load(f"qtbase_{_lang}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
                app.installTranslator(qt)
                app._gaday_qt_tr = qt
        except Exception:
            pass


def uninstall(app=None) -> None:
    """Put Qt's methods back as they were (used by tests; the app keeps its language until it closes)."""
    global _installed
    while _patched:
        cls, name, before = _patched.pop()
        if before is _MISSING:
            try:
                delattr(cls, name)
            except AttributeError:
                pass
        else:
            setattr(cls, name, before)
    from PySide6.QtWidgets import QApplication
    app = app or QApplication.instance()
    if app is not None:
        f = getattr(app, "_gaday_polisher", None)
        if f is not None:
            app.removeEventFilter(f)
            app._gaday_polisher = None
        t = getattr(app, "_gaday_qt_tr", None)
        if t is not None:
            app.removeTranslator(t)
            app._gaday_qt_tr = None
    _installed = False


def translate_widget(w) -> None:
    from PySide6 import QtWidgets as W
    if isinstance(w, (W.QLabel, W.QAbstractButton)):
        t = w.text()
        n = tr(t)
        if n != t:
            w.setText(n)
    for get, put in (("toolTip", "setToolTip"), ("windowTitle", "setWindowTitle")):
        t = getattr(w, get)()
        if t and tr(t) != t:
            getattr(w, put)(t)
    if isinstance(w, (W.QLineEdit, W.QPlainTextEdit, W.QTextEdit)):
        t = w.placeholderText()
        if t:
            w.setPlaceholderText(t)
    if isinstance(w, W.QGroupBox):
        w.setTitle(w.title())
    if isinstance(w, W.QComboBox):
        for i in range(w.count()):
            t = w.itemText(i)
            n = tr(t)
            if n != t:
                w.setItemText(i, n)
    if isinstance(w, W.QListWidget) and not _skipped(w):
        for i in range(w.count()):
            it = w.item(i)
            t = it.text()
            n = tr(t, exact_only=True)
            if n != t:
                it.setText(n)


# 0.75: English has its rule too (a person in Korea with an English interface got Korean answers), and none of them
# lets the place, or the language of an attached file or picture, choose the language
_NOT_BY = (" Their location, place names, and the language of an attached file, picture or web page never decide the "
           "language of your answer; keep code, file names and quoted text as they are.")
ANSWER_RULE = {"en": ("\n\nThe person uses Gaday with an English interface. Answer in English unless they write their message "
                      "in another language or ask you to answer in one (then use that language)." + _NOT_BY),
               "ru": ("\n\nThe person uses Gaday with a Russian interface. Answer in Russian unless they write their message "
                      "in another language or ask you to answer in one (then use that language)." + _NOT_BY),
               "ko": ("\n\nThe person uses Gaday with a Korean interface. Answer in Korean (polite 존댓말) unless they write "
                      "their message in another language or ask you to answer in one (then use that language)." + _NOT_BY)}


def answer_rule(lang: str | None = None) -> str:
    """A line for the models' instructions: answer in the interface language, unless the person writes in or asks for
    another one (0.75: also in English; before, English had no rule and the place in the prompt could pick Korean).

    ``lang`` is the language of the page a phone message came from; without it the PC's interface language counts."""
    return ANSWER_RULE.get(lang if lang in LANGS else _lang, "")
