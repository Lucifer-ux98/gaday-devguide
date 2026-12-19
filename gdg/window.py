"""Gaday DevGuide's window: the projects it learnt on the left (Learn a folder, Learn a program), the project and its
conversation on the right, in Gaday AI's glass (shell.py): live blur, opacity and the rest of Appearance (◐), the
Windows 11 title bar, Gaday's message bubbles, answers and message box.

Everything slow (starting Ollama, learning, answering) runs on a worker thread and reaches the window only through
``Bridge`` signals (Qt widgets are changed only on the window's thread).
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n import skip as i18n_skip
from app.i18n import tr
from app.ui import frameless, glass, theme
from app.ui.auto_grow import AutoGrowTextEdit
from app.ui.glass import GlassSurface
from app.ui.icons import IconButton
from app.ui.message_parts import MarkdownView, UserBubble
from app.ui.titlebar import TITLEBAR_H
from app.ui.widgets import button, label

from . import APP_NAME, __version__, brand
from .guide import (
    _PATH_RX,
    MIN_CTX,
    NUM_CTX,
    Guide,
    GuideModels,
    GuideTools,
    context_for,
    describe_call,
    is_context_error,
    is_memory_error,
)
from .learn import learn, open_index
from .watch import FolderWatch
from .ollama_life import OllamaLife
from .projects import Project, ProjectStore, load_chat, save_chat
from .shell import GlassShell, Settings

log = logging.getLogger("gdg.window")
SIDEBAR_W = 272
SIDEBAR_SETTING = "sidebar_open"      # remembered between sessions
NARROW_W = 820                        # a window narrower than this folds the sidebar away by itself
MODEL_SETTING = "model"
AUTO_REFRESH_SETTING = "auto_refresh"


class Bridge(QObject):
    status = Signal(str)            # the line at the bottom of the sidebar
    ready = Signal(object)          # {"chats": [...], "embed": "", "model": ""}
    no_ollama = Signal(str)         # Ollama is missing or would not start
    progress = Signal(str)          # learning: what it is reading
    learned = Signal(object, str)   # (project, error or "")
    event = Signal(object)          # an answer's Event
    answer_failed = Signal(str)


def open_in_editor(full: Path, line: int) -> None:
    """A file named in an answer: VS Code at that line when it is installed, otherwise the file's own program."""
    code = shutil.which("code") or shutil.which("code.cmd")
    if code:
        subprocess.Popen([code, "-g", f"{full}:{max(1, line)}"], close_fds=True)
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(full)))


def ago(t: float) -> str:
    if not t:
        return tr("not learnt yet")
    d = time.time() - t
    if d < 90:
        return tr("just now")
    if d < 3600:
        return tr("{} min ago").replace("{}", str(int(d // 60)))
    if d < 86400:
        return tr("{} h ago").replace("{}", str(int(d // 3600)))
    return time.strftime("%Y-%m-%d", time.localtime(t))


class Conversation(QScrollArea):
    """Your questions as Gaday's bubbles and DevGuide's answers as Gaday's answers (Markdown, code blocks)."""
    link = Signal(QUrl)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        self.inner = QWidget()
        self.inner.setAutoFillBackground(False)
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(4, 8, 14, 8)
        self.lay.setSpacing(10)
        self.lay.addStretch(1)
        self.setWidget(self.inner)
        self.live: MarkdownView | None = None
        self.steps: QLabel | None = None
        self.verticalScrollBar().rangeChanged.connect(lambda _a, b: self._stick and self.verticalScrollBar().setValue(b))
        self._stick = True

    def clear(self) -> None:
        while self.lay.count() > 1:
            it = self.lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()                                 # gone at once (deleteLater waits for the event loop)
                w.setParent(None)
                w.deleteLater()
        self.live, self.steps = None, None

    def _add(self, w: QWidget, right: bool = False) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        holder = QWidget()
        holder.setLayout(row)
        if right:
            row.addStretch(1)
            row.addWidget(w, 0, Qt.AlignmentFlag.AlignRight)
        else:
            row.addWidget(w, 1)
        self.lay.insertWidget(self.lay.count() - 1, holder)
        self._stick = True

    def add_user(self, text: str) -> None:
        b = UserBubble(text)
        b.setMaximumWidth(640)
        self._add(b, right=True)

    def add_answer(self, md: str) -> MarkdownView:
        v = MarkdownView()
        v.setOpenExternalLinks(False)
        v.setOpenLinks(False)
        v.anchorClicked.connect(self.link)
        v.set_markdown(md)
        self._add(v)
        return v

    def start_answer(self) -> None:
        self.steps = label("", "faint", wrap=True)
        i18n_skip(self.steps)
        self._add(self.steps)
        self.live = self.add_answer("")

    def set_steps(self, lines: list[str]) -> None:
        if self.steps is not None:
            self.steps.setText("\n".join("· " + x for x in lines[-6:]))
            self.steps.setVisible(bool(lines))

    def theme_changed(self) -> None:
        for v in self.inner.findChildren(MarkdownView):
            v.theme_changed()
        for b in self.inner.findChildren(UserBubble):
            b.theme_changed()


class DevGuideWindow(GlassShell):
    def __init__(self, client, *, settings: Settings | None = None, store: ProjectStore | None = None,
                 life: OllamaLife | None = None, start: bool = True, pick_folder=None, pick_program=None, confirm=None):
        super().__init__(settings or Settings(), APP_NAME)
        self.client = client
        self.models = GuideModels(client)
        self.life = life or OllamaLife(client)
        self.store = store or ProjectStore()
        self.bridge = Bridge()
        self.pick_folder = pick_folder or (lambda: QFileDialog.getExistingDirectory(self, tr("Choose a project folder")))
        self.pick_program = pick_program or (lambda: QFileDialog.getOpenFileName(
            self, tr("Choose a program"), "", tr("Programs") + " (*.exe *.dll)")[0])
        self.confirm = confirm or (lambda title, text, yes, no: frameless.confirm(self, title, text, yes=yes, no=no))
        self.project: Project | None = None
        self.ix = None
        self.guide: Guide | None = None
        self.chat: list[dict] = []
        self.hello_view = None               # the greeting while the conversation is empty (rewritten once learnt)
        self.model = ""
        self.embed_model = ""
        self.ready = False
        self.busy = ""                       # "" | "learning" | "answering"
        self.cancel = threading.Event()
        self.draft = ""
        self.step_lines: list[str] = []
        self._dirty = False
        self.vram: tuple[int | None, int | None] = (None, None)
        self.setWindowIcon(brand.app_icon())
        self._refresh_pending = False
        self._learn_stats: dict = {}
        self.watch = FolderWatch(self)
        self.watch.changed.connect(self._files_changed)
        self._build()
        b = self.bridge
        b.status.connect(self._set_status)
        b.ready.connect(self._on_ready)
        b.no_ollama.connect(self._on_no_ollama)
        b.progress.connect(self._on_progress)
        b.learned.connect(self._on_learned)
        b.event.connect(self._on_event)
        b.answer_failed.connect(self._on_answer_failed)
        self._paint = QTimer(self)
        self._paint.setInterval(90)
        self._paint.timeout.connect(self._repaint_live)
        self.refresh_projects()
        last = self.store.get(str(self.db.get_setting("last_project", "")))
        self.show_project(last or (self.store.items[0] if self.store.items else None))
        if start:
            QTimer.singleShot(0, self.start)

    # -- layout --------------------------------------------------------------------------------------------------
    def _build(self) -> None:
        root = QHBoxLayout(self.body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # the sidebar
        self.sidebar = GlassSurface(layer="sidebar")
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(SIDEBAR_W)
        sl = QVBoxLayout(self.sidebar)
        sl.setContentsMargins(14, 12, 14, 14)
        sl.setSpacing(theme.SPACE["sm"])
        brand_row = QHBoxLayout()
        self.logo = QLabel()
        self.logo.setPixmap(brand.pixmap(26, self.devicePixelRatioF()))
        self.logo.setFixedSize(26, 26)
        brand_row.addWidget(self.logo)
        name = label(APP_NAME, "brand")
        i18n_skip(name)
        f = name.font()
        f.setPointSizeF(f.pointSizeF() + 2)
        f.setBold(True)
        name.setFont(f)
        brand_row.addWidget(name, 1)
        sl.addLayout(brand_row)
        sl.addSpacing(6)
        self.learn_folder_btn = button("Learn a folder", "primary", tip="Pick a project folder: DevGuide reads its code "
                                                                        "and documents and answers your questions about it")
        self.learn_folder_btn.clicked.connect(self.learn_folder)
        sl.addWidget(self.learn_folder_btn)
        self.learn_program_btn = button("Learn a program (.exe)", "side", tip="Pick a program: DevGuide reads the .exe "
                                        "(never runs it) and the help, docs and settings next to it")
        self.learn_program_btn.clicked.connect(self.learn_program)
        sl.addWidget(self.learn_program_btn)
        sl.addSpacing(8)
        sl.addWidget(label("PROJECTS", "section"))
        self.list = QListWidget()
        self.list.setObjectName("projects")
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(lambda it: self.show_project(self.store.get(it.data(Qt.ItemDataRole.UserRole))))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._project_menu)
        i18n_skip(self.list)
        sl.addWidget(self.list, 1)
        self.empty_list = label("Nothing learnt yet.", "faint", wrap=True)
        sl.addWidget(self.empty_list)
        sl.addWidget(label("Model", "faint"))
        self.model_box = QComboBox()
        self.model_box.setAccessibleName("Model")
        self.model_box.setToolTip("The model on this PC that answers (from Ollama)")
        i18n_skip(self.model_box)
        self.model_box.activated.connect(lambda _i: self._model_chosen())
        # 0.80.13 (1.1.0): Ollama and models, as in Gaday AI: install or start Ollama, download and remove models
        self.models_btn = IconButton("gear", "Ollama and models: install Ollama, download or remove models",
                                     "Ollama and models")
        self.models_btn.clicked.connect(self.open_models)
        mrow = QHBoxLayout()
        mrow.setContentsMargins(0, 0, 0, 0)
        mrow.setSpacing(6)
        mrow.addWidget(self.model_box, 1)
        mrow.addWidget(self.models_btn)
        sl.addLayout(mrow)
        self.status = label("", "faint", wrap=True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        sl.addWidget(self.status)
        self.install_btn = button("Install Ollama…", "side", tip="Download Ollama's official installer, check its "
                                  "signature and install it (asks first)")
        self.install_btn.clicked.connect(self.install_ollama)
        self.install_btn.hide()
        sl.addWidget(self.install_btn)
        # as in Gaday AI: the sidebar slides inside a strip that clips it, at its own full width, so its content never
        # re-wraps while it moves; only the strip's width changes
        self.side_clip = QWidget()
        self.side_clip.setObjectName("sideClip")
        self.side_clip.setFixedWidth(SIDEBAR_W)
        self.sidebar.setParent(self.side_clip)
        self.side_clip.installEventFilter(self)
        root.addWidget(self.side_clip)
        self._sidebar_open = True
        self._folded_by_width = False
        self._side_anim = None
        # the page
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(24, 0, 24, 14)
        pl.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.side_toggle = button("‹", "caption", tip="Hide or show the sidebar (Ctrl+B)")
        self.side_toggle.setFixedSize(30, 30)
        self.side_toggle.setAccessibleName("Sidebar")
        self.side_toggle.clicked.connect(self.toggle_sidebar)
        top.addWidget(self.side_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addSpacing(6)
        self.title = label("", "title")
        i18n_skip(self.title)
        top.addWidget(self.title, 1)
        self.look_btn = IconButton("contrast", "Appearance: opacity, blur, theme, language (Ctrl+Shift+A)", "Appearance")
        self.look_btn.clicked.connect(lambda: self.open_appearance(self.look_btn))
        top.addWidget(self.look_btn)
        self.caption_room = QWidget()
        self.caption_room.setFixedWidth(0)
        top.addWidget(self.caption_room)
        topw = QWidget()
        topw.setFixedHeight(TITLEBAR_H + 8)
        topw.setLayout(top)
        pl.addWidget(topw)
        self.caption_widgets = [self.look_btn, self.side_toggle]
        self.pages = QStackedWidget()
        self.pages.addWidget(self._welcome())
        self.pages.addWidget(self._project_page())
        pl.addWidget(self.pages, 1)
        root.addWidget(page, 1)
        QShortcut(QKeySequence("Ctrl+Shift+A"), self, lambda: self.open_appearance(self.look_btn))
        QShortcut(QKeySequence("F11"), self, self.toggle_full_screen)
        QShortcut(QKeySequence("Ctrl+O"), self, self.learn_folder)
        QShortcut(QKeySequence("Ctrl+Shift+O"), self, self.learn_program)
        QShortcut(QKeySequence("Ctrl+L"), self, self.new_conversation)
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        if not self.db.get_setting(SIDEBAR_SETTING, True):
            self.set_sidebar(False, animate=False, save=False)

    def _welcome(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(60, 0, 60, 0)
        lay.addStretch(2)
        mark = QLabel()
        mark.setPixmap(brand.pixmap(112, self.devicePixelRatioF()))
        mark.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(mark)
        lay.addSpacing(10)
        t = label(APP_NAME, "title")
        i18n_skip(t)
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(t)
        sub = label("Pick a project folder or a program. DevGuide learns it, then answers your questions about it: how it "
                    "works, where things are, how to change or use it.", "muted", wrap=True)
        sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(sub)
        lay.addSpacing(14)
        row = QHBoxLayout()
        row.addStretch(1)
        a = button("Learn a folder", "primary")
        a.setMinimumWidth(200)
        a.clicked.connect(self.learn_folder)
        b = button("Learn a program (.exe)", "side")
        b.setMinimumWidth(200)
        b.clicked.connect(self.learn_program)
        row.addWidget(a)
        row.addSpacing(10)
        row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(14)
        note = label("Everything stays on this PC: DevGuide reads, with the models you already have in Ollama. It never "
                     "changes, runs or uploads what it learns.", "faint", wrap=True)
        note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(note)
        lay.addStretch(3)
        return w

    def _project_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.head = GlassSurface()
        hl = QVBoxLayout(self.head)
        hl.setContentsMargins(18, 12, 18, 12)
        hl.setSpacing(4)
        self.facts = label("", "muted", wrap=True)
        i18n_skip(self.facts)
        hl.addWidget(self.facts)
        self.path_label = label("", "faint")
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        i18n_skip(self.path_label)
        hl.addWidget(self.path_label)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.relearn_btn = button("Learn again", "ghost", tip="Read the project again (only what changed)")
        self.relearn_btn.clicked.connect(lambda: self.start_learning(self.project))
        self.open_btn = button("Open its folder", "ghost")
        self.open_btn.clicked.connect(lambda: self.project and QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.project.folder))))
        self.new_btn = button("New conversation", "ghost", tip="Start over with this project (Ctrl+L)")
        self.new_btn.clicked.connect(self.new_conversation)
        for b in (self.relearn_btn, self.open_btn, self.new_btn):
            row.addWidget(b)
        self.auto_box = QCheckBox(tr("Update when files change"))
        self.auto_box.setToolTip(tr("When the project's files change, DevGuide reads again only what changed"))
        self.auto_box.setChecked(bool(self.db.get_setting(AUTO_REFRESH_SETTING, True)))
        self.auto_box.toggled.connect(self._auto_toggled)
        row.addSpacing(8)
        row.addWidget(self.auto_box)
        row.addStretch(1)
        self.progress = label("", "faint")
        i18n_skip(self.progress)
        row.addWidget(self.progress)
        hl.addLayout(row)
        lay.addWidget(self.head)
        self.conv = Conversation()
        self.conv.link.connect(self._open_link)
        lay.addWidget(self.conv, 1)
        self.composer = GlassSurface(layer="composer")
        self.composer.setObjectName("composer")
        m = self.composer.contentsMargins()
        cl = QVBoxLayout(self.composer)
        cl.setContentsMargins(m.left() + 10, m.top() + 6, m.right() + 10, m.bottom() + 6)
        cl.setSpacing(2)
        self.input = AutoGrowTextEdit(min_height=40, max_lines=10)
        self.input.setProperty("kind", "composer")
        self.input.setPlaceholderText("Ask about this project…")
        self.input.setAccessibleName("Question")
        self.input.installEventFilter(self)
        cl.addWidget(self.input)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.hint = label("", "faint")
        i18n_skip(self.hint)
        bar.addWidget(self.hint, 1)
        self.send_btn = IconButton("send", "Send (Enter)", "Send", kind="primary")
        self.send_btn.clicked.connect(self.send_or_stop)
        bar.addWidget(self.send_btn)
        cl.addLayout(bar)
        lay.addWidget(self.composer)
        return w

    def place_caption(self) -> None:
        super().place_caption()
        if hasattr(self, "caption_room"):
            self.caption_room.setFixedWidth(self.caption_reserve())

    def eventFilter(self, obj, ev):
        if obj is getattr(self, "side_clip", None) and ev.type() == ev.Type.Resize:
            self._place_sidebar()
        if obj is getattr(self, "input", None) and ev.type() == ev.Type.KeyPress:
            if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.send_or_stop()
                return True
        return super().eventFilter(obj, ev)

    def theme_changed(self) -> None:
        self.conv.theme_changed()

    def restart_requested(self) -> None:
        import os
        import sys
        self.close()
        args = sys.argv if getattr(sys, "frozen", False) else [sys.executable] + sys.argv
        try:
            subprocess.Popen(args, close_fds=True, cwd=os.getcwd())
        except OSError:
            log.exception("could not start DevGuide again")
        QApplication.quit()

    # -- Ollama and the model ------------------------------------------------------------------------------------
    def start(self) -> None:
        self.bridge.status.emit(tr("Starting Ollama…"))

        def work():
            try:
                if not self.life.ensure():
                    self.bridge.no_ollama.emit(tr("Ollama is not installed on this PC, or it would not start. DevGuide "
                                                  "answers with the language models in Ollama."))
                    return
                names = self.models.installed()
                chats = self.models.chat_models(names)
                info = {"chats": chats, "embed": self.models.embedding_model(names),
                        "best": self.models.default_model(names), "sizes": {}}
                try:
                    info["sizes"] = {m.name: m.size for m in self.client.list_models()}
                except Exception:
                    pass
                try:
                    from app.backend.hardware import detect_hardware
                    hw = detect_hardware()
                    self.vram = (hw.vram_total, hw.vram_free)
                except Exception:
                    self.vram = (None, None)
                self.bridge.ready.emit(info)
            except Exception as e:
                log.exception("start failed")
                self.bridge.no_ollama.emit(f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True, name="gdg-start").start()

    def _on_ready(self, info: dict) -> None:
        self.ready = True
        self.install_btn.hide()
        self.embed_model = info.get("embed", "")
        self._sizes = info.get("sizes") or {}
        chats = info.get("chats") or []
        self.model_box.clear()
        for n in chats:
            self.model_box.addItem(n, n)
        saved = str(self.db.get_setting(MODEL_SETTING, "") or "")
        pick = saved if saved in chats else info.get("best", "")
        if pick:
            self.model_box.setCurrentIndex(self.model_box.findData(pick))
        if not chats:
            self._set_status(tr("No language model is installed in Ollama. Press the gear next to the model box to "
                                "download one."))
        self._model_chosen(save=False)
        self._sync()

    def _on_no_ollama(self, why: str) -> None:
        self.ready = False
        self._set_status(why)
        self.install_btn.setVisible(not self.life.client.is_reachable())
        self._sync()

    def install_ollama(self) -> None:
        if not self.confirm(tr("Install Ollama?"), tr("DevGuide downloads the official Ollama installer from ollama.com, "
                                                      "checks its digital signature and installs it. No language model "
                                                      "is downloaded."), tr("Install"), tr("Not now")):
            return
        self.install_btn.setEnabled(False)

        def work():
            try:
                from app.backend.ollama_installer import install_ollama
                install_ollama(client=self.client, on_status=self.bridge.status.emit)
                self.bridge.status.emit(tr("Ollama is installed."))
                self.start()
            except Exception as e:
                self.bridge.no_ollama.emit(str(e))
        threading.Thread(target=work, daemon=True, name="gdg-install").start()

    def open_models(self):
        """The gear: Ollama and models (models_panel.ModelsDialog), one window kept while DevGuide runs, so a download
        goes on when it is closed and shows its progress when it is opened again."""
        from .models_panel import ModelsDialog
        if getattr(self, "_models_dlg", None) is None:
            self._models_dlg = ModelsDialog(self, catalog=getattr(self, "catalog", None),
                                            hardware=getattr(self, "hardware", None))
        else:
            self._models_dlg.refresh()
        self._models_dlg.show()
        self._models_dlg.raise_()
        return self._models_dlg

    def _model_chosen(self, save: bool = True) -> None:
        self.model = self.model_box.currentData() or ""
        if save and self.model:
            self.db.set_setting(MODEL_SETTING, self.model)
        self.guide = None                          # made again for the next question
        if self.model:
            ctx = context_for(int(getattr(self, "_sizes", {}).get(self.model, 0)), *self.vram)
            meaning = tr("searching by meaning with {}").replace("{}", self.embed_model) if self.embed_model else \
                tr("searching by words (install an embedding model such as bge-m3 to search by meaning)")
            self._set_status(tr("Ready") + f" · {self.model} · {ctx} " + tr("tokens") + " · " + meaning)
        self._sync()

    def _set_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.setToolTip(text)

    # -- projects --------------------------------------------------------------------------------------------------
    def refresh_projects(self) -> None:
        cur = self.project.id if self.project else ""
        self.list.clear()
        for p in self.store.items:
            mark = "▣" if p.kind == "program" else "▤"
            it = QListWidgetItem(f"{mark}  {p.name}")
            it.setData(Qt.ItemDataRole.UserRole, p.id)
            it.setToolTip(p.path)
            self.list.addItem(it)
            if p.id == cur:
                self.list.setCurrentItem(it)
        self.empty_list.setVisible(not self.store.items)

    def learn_folder(self) -> None:
        path = self.pick_folder()
        if path:
            self._learn_new("folder", path)

    def learn_program(self) -> None:
        path = self.pick_program()
        if path:
            self._learn_new("program", path)

    def _learn_new(self, kind: str, path: str) -> None:
        p = Path(path)
        if kind == "folder":
            if not p.is_dir():
                return
            if p.anchor and p.resolve() == Path(p.anchor):
                frameless.inform(self, tr("Pick a project folder"), tr("A whole drive is too much to learn. Pick the "
                                                                       "folder of one project."))
                return
        elif not (p.is_file() and p.suffix.lower() in (".exe", ".dll")):
            frameless.inform(self, tr("Pick a program"), tr("Pick a program file (.exe) or a library (.dll)."))
            return
        proj = self.store.add(kind, str(p))
        self.refresh_projects()
        self.show_project(proj)
        if not proj.learned:
            self.start_learning(proj)

    def show_project(self, p: Project | None) -> None:
        if self.busy == "answering":
            self.cancel.set()
        if self.ix is not None:
            try:
                self.ix.close()
            except Exception:
                pass
            self.ix = None
        self.project, self.guide = p, None
        self.conv.clear()
        self.hello_view = None
        if p is None:
            self.watch.stop()
            self.pages.setCurrentIndex(0)
            self.title.setText("")
            self._sync()
            return
        self.db.set_setting("last_project", p.id)
        self.pages.setCurrentIndex(1)
        self.title.setText(p.name)
        self.path_label.setText(p.path)
        self._facts()
        self.chat = load_chat(p)
        self.hello_view = self.conv.add_answer(self._hello(p)) if not self.chat else None
        self._watch_project(p)
        for m in self.chat:
            (self.conv.add_user if m["role"] == "user" else self.conv.add_answer)(m["content"])
        self.refresh_projects()
        self._sync()

    def _hello(self, p: Project) -> str:
        if not p.learned:
            return (tr("**Ask me about this program.**") if p.kind == "program" else
                    tr("**Ask me about this project.**")) + "\n\n" + tr("Learning it first…")
        if p.kind == "program":
            s = p.summary or {}
            made = ", ".join(s.get("made_with") or [])
            n = int(s.get("docs") or 0)
            docs = (tr("I also read {} documents about it that I found on this PC (its manual, help, readme…).")
                    .replace("{}", str(n)) if n > 1 else
                    tr("I also read a document about it that I found on this PC.") if n == 1 else
                    tr("I found no manual or help for it on this PC; I answer from the program and its folder."))
            return (tr("**Ask me about this program.**") + "\n\n" + tr("I read its file and the files next to it (I never "
                    "ran it)") + (f": {made}." if made else ".") + " " + docs + "\n\n*" + tr("For example:") + "* " +
                    tr("“What is this program for?” · “How do I use it?” · “What command-line options does it "
                       "have?” · “Where does it keep its settings?”"))
        return (tr("**Ask me about this project.**") + "\n\n*" + tr("For example:") + "* " +
                tr("“How is this project organised?” · “Where does the program start?” · “How do I build and run it?” · "
                   "“Where would I change …?”"))

    def _facts(self) -> None:
        p = self.project
        if p is None:
            return
        parts = [tr("Program") if p.kind == "program" else tr("Folder")]
        if p.kind == "program":
            s = p.summary or {}
            for k in ("version", "company"):
                if s.get(k):
                    parts.append(str(s[k]))
            if s.get("made_with"):
                parts.append(", ".join(s["made_with"][:3]))
            if s.get("docs"):
                parts.append(tr("{} documents").replace("{}", str(s["docs"])) if int(s["docs"]) > 1
                             else tr("1 document"))
        if p.learned:
            parts.append(tr("{} files").replace("{}", f"{p.files:,}"))
            if p.languages:
                parts.append(" ".join(e for e, _n in p.languages[:5]))
        parts.append(tr("learnt") + " " + ago(p.learned))
        if p.note:
            parts.append(tr(p.note))
        if not p.exists():
            parts.append(tr("not found on this PC any more"))
        self.facts.setText(" · ".join(parts))

    def _project_menu(self, pos) -> None:
        it = self.list.itemAt(pos)
        if it is None:
            return
        p = self.store.get(it.data(Qt.ItemDataRole.UserRole))
        if p is None:
            return
        m = QMenu(self)
        m.addAction(tr("Learn again"), lambda: (self.show_project(p), self.start_learning(p)))
        m.addAction(tr("Open its folder"), lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.folder))))
        m.addAction(tr("Rename…"), lambda: self._rename(p))
        m.addSeparator()
        m.addAction(tr("Forget this project"), lambda: self._forget(p))
        m.exec(self.list.mapToGlobal(pos))

    def _rename(self, p: Project) -> None:
        name = frameless.get_text(self, tr("Rename"), tr("Name"), p.name)
        if name:
            self.store.rename(p.id, name)
            self.refresh_projects()
            if self.project and self.project.id == p.id:
                self.title.setText(self.store.get(p.id).name)

    def _forget(self, p: Project) -> None:
        if not self.confirm(tr("Forget this project?"), tr("DevGuide forgets what it learnt about it and the "
                                                           "conversation. The project itself is not touched."),
                            tr("Forget"), tr("Keep")):
            return
        if self.project and self.project.id == p.id:
            self.show_project(None)
        self.store.forget(p.id)
        self.refresh_projects()
        self.show_project(self.store.items[0] if self.store.items else None)

    # -- learning --------------------------------------------------------------------------------------------------
    def start_learning(self, p: Project | None, quick: bool = False) -> None:
        if p is None or self.busy:
            return
        if self.ix is not None:
            self.ix.close()
            self.ix = None
        self.guide = None
        self.busy = "learning"
        self._quick = quick
        self.cancel = threading.Event()
        self.progress.setText(tr("Updating: reading what changed…") if quick else tr("Learning…"))
        self._sync()
        cancel, client, emb = self.cancel, self.client, self.embed_model
        stats: dict = {}
        self._learn_stats = stats

        def work():
            try:
                done = learn(p, progress=self.bridge.progress.emit, cancel=cancel,
                             embed=(lambda m, t: client.embed(m, t)) if emb else None, embed_model=emb,
                             quick=quick, stats=stats)
                if emb:
                    self.life.use(emb)
                self.bridge.learned.emit(done, "")
            except Exception as e:
                log.exception("learning failed")
                self.bridge.learned.emit(p, f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True, name="gdg-learn").start()

    def _on_progress(self, text: str) -> None:
        self.progress.setText(tr(text))

    def _on_learned(self, p: Project, error: str) -> None:
        self.busy = ""
        if error:
            p.note = error[:300]
            self.progress.setText(tr("Learning failed:") + " " + error[:200])
        elif getattr(self, "_quick", False):
            n = int(self._learn_stats.get("changed", 0)) + int(self._learn_stats.get("removed", 0))
            self.progress.setText(tr("Up to date.") if not n else
                                  tr("Updated: 1 file read again.") if n == 1 else
                                  tr("Updated: {} files read again.").replace("{}", str(n)))
        else:
            self.progress.setText(tr("Learnt.") if p.learned else tr(p.note or "Stopped."))
        self._quick = False
        self.store.update(p)
        if self.project and self.project.id == p.id:
            self.project = p
            self.title.setText(p.name)
            self._facts()
            if self.hello_view is not None and not self.chat:     # what it learnt (the documents it found) now
                self.hello_view.set_markdown(self._hello(p))
            self._watch_project(p)                               # new folders too
        self._run_pending_refresh()
        self.refresh_projects()
        self._sync()

    # -- asking ------------------------------------------------------------------------------------------------------
    def _sync(self) -> None:
        p = self.project
        learnt = bool(p and p.learned)
        busy = bool(self.busy)
        self.learn_folder_btn.setEnabled(not busy)
        self.learn_program_btn.setEnabled(not busy)
        self.relearn_btn.setEnabled(not busy and bool(p and p.exists()))
        self.relearn_btn.setText(tr("Learn again") if learnt else tr("Learn it"))
        self.new_btn.setEnabled(not busy and bool(self.chat))
        can = self.ready and bool(self.model) and learnt
        self.input.setEnabled(can and self.busy != "learning")
        self.send_btn.setEnabled(self.busy == "answering" or (can and not busy))
        self.send_btn.set_icon("stop" if busy else "send")
        self.send_btn.setToolTip(tr("Stop") if busy else tr("Send (Enter)"))
        if not self.ready:
            self.hint.setText(tr("Waiting for Ollama…"))
        elif not self.model:
            self.hint.setText(tr("No model to answer with."))
        elif p is not None and not learnt:
            self.hint.setText(tr("Learning it first…") if self.busy == "learning" else tr("Press Learn it first."))
        else:
            self.hint.setText(f"{self.model}")

    def send_or_stop(self) -> None:
        if self.busy:
            self.cancel.set()
            return
        q = self.input.toPlainText().strip()
        if not q or self.project is None or not self.project.learned or not self.model:
            return
        self.input.clear()
        self.ask(q)

    def ask(self, question: str) -> None:
        p = self.project
        if self.ix is None:
            self.ix = open_index(p)
        if self.guide is None:
            hist = []
            pending = None
            for m in self.chat:
                if m["role"] == "user":
                    pending = m["content"]
                elif pending is not None:
                    hist.append((pending, m["content"]))
                    pending = None
            ctx = context_for(int(getattr(self, "_sizes", {}).get(self.model, 0)), *self.vram)
            self.guide = Guide(self.client, self.ix, self.model, embed_model=self.embed_model,
                               use_tools=self.models.can_use_tools(self.model), num_ctx=ctx, project=p, history=hist)
        self.life.use(self.model, self.embed_model)
        self.chat.append({"role": "user", "content": question, "t": time.time()})
        save_chat(p, self.chat)
        self.conv.add_user(question)
        self.conv.start_answer()
        self.draft, self.step_lines = "", []
        self.busy = "answering"
        self.cancel = threading.Event()
        self._sync()
        self._paint.start()
        guide, cancel = self.guide, self.cancel

        def work():
            try:
                for ev in guide.ask(question, cancel):
                    if cancel.is_set():
                        break
                    self.bridge.event.emit(ev)
                if cancel.is_set():
                    self.bridge.answer_failed.emit("stopped")
            except Exception as e:
                if cancel.is_set():
                    self.bridge.answer_failed.emit("stopped")
                elif is_memory_error(e):
                    self.bridge.answer_failed.emit("memory")
                elif is_context_error(e):
                    log.warning("the prompt did not fit even after shortening: %s", e)
                    self.bridge.answer_failed.emit("context")
                else:
                    log.exception("answer failed")
                    self.bridge.answer_failed.emit(f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True, name="gdg-ask").start()

    def _on_event(self, ev) -> None:
        if ev.kind == "status":
            self.step_lines.append(tr(ev.text))
            self.conv.set_steps(self.step_lines)
        elif ev.kind == "tool":
            self.step_lines.append(tr(ev.text))
            self.conv.set_steps(self.step_lines)
        elif ev.kind == "delta":
            self.draft += ev.text
            self._dirty = True
        elif ev.kind == "reset":
            self.draft = ""
            self._dirty = True
        elif ev.kind == "done":
            self._finish(self.answer_block(ev.text, ev.sources))

    def _repaint_live(self) -> None:
        if self._dirty and self.conv.live is not None:
            self._dirty = False
            self.conv.live.set_markdown(self.draft)

    def _finish(self, md: str) -> None:
        self._paint.stop()
        if self.conv.live is not None:
            self.conv.live.set_markdown(md)
        if self.conv.steps is not None:
            self.conv.steps.setVisible(False)
        self.chat.append({"role": "assistant", "content": md, "t": time.time()})
        if self.project is not None:
            save_chat(self.project, self.chat)
        self.busy = ""
        self.conv.live = None
        self._sync()
        self.input.setFocus()
        self._run_pending_refresh()

    # -- the sidebar ---------------------------------------------------------------------------------------------------
    def toggle_sidebar(self) -> None:
        """Ctrl+B or ‹ / ›: hide or show the sidebar (the choice is remembered; the window's width no longer decides)."""
        self._folded_by_width = False
        self.set_sidebar(not self._sidebar_open)

    def set_sidebar(self, open_: bool, *, animate: bool = True, save: bool = True) -> None:
        self._sidebar_open = bool(open_)
        if save:
            self.db.set_setting(SIDEBAR_SETTING, self._sidebar_open)
        self.side_toggle.setText("‹" if self._sidebar_open else "›")
        target = SIDEBAR_W if self._sidebar_open else 0
        if self._side_anim is not None:
            self._side_anim.stop()
            self._side_anim = None
        start = self.side_clip.width()
        if animate and glass.STATE.animations and start != target and self.isVisible():
            from PySide6.QtCore import QEasingCurve, QVariantAnimation
            a = QVariantAnimation(self)
            a.setDuration(260)
            try:
                from app.ui import gc_guard
                gc_guard.pause(400)                          # no garbage collection halfway through the slide
            except Exception:                                # noqa: BLE001
                pass
            a.setStartValue(start)
            a.setEndValue(target)
            a.setEasingCurve(QEasingCurve.Type.OutCubic if target else QEasingCurve.Type.InOutCubic)
            a.valueChanged.connect(lambda v: self.side_clip.setFixedWidth(max(0, int(v))))
            a.finished.connect(lambda: self._sidebar_settled(target))
            self._side_anim = a
            a.start()
        else:
            self._sidebar_settled(target)

    def _sidebar_settled(self, target: int) -> None:
        self._side_anim = None
        self.side_clip.setFixedWidth(target)
        self.sidebar.setVisible(target > 0)                  # hidden: not reachable with Tab either
        self._place_sidebar()

    def _place_sidebar(self) -> None:
        """The sidebar keeps its full width; the strip shows its right part while it slides in or out."""
        w = self.side_clip.width()
        if w > 0:
            self.sidebar.setVisible(True)
        self.sidebar.setGeometry(w - SIDEBAR_W, 0, SIDEBAR_W, self.side_clip.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # a narrow window folds the sidebar away by itself, and a wide one brings it back if it was folded that way
        if self.width() < NARROW_W and self._sidebar_open:
            self._folded_by_width = True
            self.set_sidebar(False, save=False)
        elif self.width() >= NARROW_W and self._folded_by_width and not self._sidebar_open:
            self._folded_by_width = False
            self.set_sidebar(True, save=False)

    # -- keeping the project up to date -----------------------------------------------------------------------------
    def _auto_on(self) -> bool:
        return self.auto_box.isChecked()

    def _auto_toggled(self, on: bool) -> None:
        self.db.set_setting(AUTO_REFRESH_SETTING, bool(on))
        self._watch_project(self.project)

    def _watch_project(self, p: Project | None) -> None:
        if p is None or not p.learned or not self._auto_on() or not p.exists():
            self.watch.stop()
            return
        files = [Path(p.path)] if p.kind == "program" else []
        try:
            ix = open_index(p)
            try:
                files += [p.folder / f for f in ix.recent_files()]
            finally:
                ix.close()
        except Exception:                                 # noqa: BLE001 - the folders alone still work
            log.exception("listing the files to watch failed")
        self.watch.watch(p.folder, files)

    def _files_changed(self) -> None:
        p = self.project
        if p is None or not p.learned or not self._auto_on():
            return
        if self.busy:
            self._refresh_pending = True                   # after the answer (or the learning) in progress
            return
        self.start_learning(p, quick=True)

    def _run_pending_refresh(self) -> None:
        if self._refresh_pending and not self.busy:
            self._refresh_pending = False
            QTimer.singleShot(0, self._files_changed)

    def _on_answer_failed(self, why: str) -> None:
        if why == "stopped":
            text = (self.draft.strip() + "\n\n" if self.draft.strip() else "") + "*" + tr("Stopped.") + "*"
        elif why == "memory":
            smaller = self._smaller_models()
            text = ("**" + tr("Not enough memory.") + "** " + tr("The model did not fit into this PC's graphics card and "
                    "memory, even with a short context ({} tokens).").replace("{}", str(MIN_CTX)) + " "
                    + (tr("Pick a smaller model in the sidebar:") + " " + ", ".join(smaller) + "." if smaller else
                       tr("Close other programs that use the graphics card (games, Gaday AI's models) and ask again.")))
        elif why == "context":
            n = self.guide.num_ctx if self.guide is not None else 0
            text = ("**" + tr("The question did not fit.") + "** "
                    + tr("Even shortened, the question and what DevGuide found did not fit the model's context "
                         "({} tokens).").replace("{}", f"{n:,}") + " "
                    + tr("Start a new conversation (Ctrl+L), ask about one thing at a time, or pick a model with a "
                         "longer context in the sidebar."))
        else:
            text = "**" + tr("Something went wrong:") + "** " + why
        self._finish(text)

    def _smaller_models(self) -> list[str]:
        sizes = getattr(self, "_sizes", {})
        cur = sizes.get(self.model, 0)
        out = [n for n, s in sorted(sizes.items(), key=lambda x: x[1]) if s and cur and s < cur * 0.7
               and self.model_box.findData(n) >= 0]
        return out[:4]

    def answer_block(self, answer: str, sources) -> str:
        known = set(self.ix.known_files()) if self.ix is not None else set()
        named = []
        for m in re.finditer(_PATH_RX.pattern + r"(?::(\d+))?", answer):
            p, line = m.group(1).rstrip("."), int(m.group(2) or 1)
            if p in known and (p, line) not in named:
                named.append((p, line))
        out = answer
        links = [f"[{p}:{ln}](gdg:{p}?line={ln})" for p, ln in named[:12]]
        if links:
            out += "\n\n**" + tr("Files in this answer:") + "** " + " · ".join(links)
        src = [f"[{s.label}](gdg:{s.path}?line={s.start})" for s in (sources or [])[:12] if not s.path.startswith("@")]
        if src:
            out += "\n\n*" + tr("Read for this answer:") + "* " + " · ".join(src)
        return out

    def _open_link(self, url: QUrl) -> None:
        if url.scheme() != "gdg":
            if url.scheme() in ("http", "https"):
                QDesktopServices.openUrl(url)
            return
        if self.ix is None or self.project is None:
            return
        m = re.search(r"line=(\d+)", url.query())
        try:
            full, rel = GuideTools(self.ix).safe_path(url.path())
        except Exception as e:
            self._set_status(str(e))
            return
        if rel.startswith("@"):
            return
        open_in_editor(full, int(m.group(1)) if m else 1)

    def new_conversation(self) -> None:
        if self.project is None or self.busy:
            return
        self.chat = []
        save_chat(self.project, self.chat)
        self.guide = None
        self.show_project(self.project)

    # -- closing ---------------------------------------------------------------------------------------------------
    def closeEvent(self, ev):
        self.cancel.set()
        self.watch.stop()
        self._set_status(tr("Closing: unloading the model and stopping the Ollama DevGuide started…"))
        QApplication.processEvents()
        try:
            out = self.life.close()
            log.info("closing: %s", out)
        except Exception:
            log.exception("closing Ollama failed")
        if self.ix is not None:
            try:
                self.ix.close()
            except Exception:
                pass
        super().closeEvent(ev)


__all__ = ["DevGuideWindow", "Bridge", "describe_call", "NUM_CTX", "__version__"]
